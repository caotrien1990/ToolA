"""CMU round-3 fixer tests (audit r2 findings HIGH-1, MEDIUM-1, MEDIUM-2).

Each mechanism test RED by behavioral ASSERTION on post-r2 code (no setup crash)
and GREEN after the r3 edit. Positive controls keep the closed r1/r2 gates.
Fixtures mirror the auditor repro shapes (mixed_native_sessions,
nested_result_anchor, tool_payload_anchor, foreign_text_after_attested_step,
production-window foreign identity, native_error_before_identity_deadline).
"""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import orchestrator_server as srv

NL = chr(10)
REAL_SESSION = "ses_dc6a5dc76ffe2ie5LpL7FVibDZ"
REAL_REQUEST = "run-064cb93a-ea8e-4364-9b2a-ec7c7fbdd500"


def _resolution(provider="framewharf", model="framewharf/qwen4-max", status="unverified"):
    return srv.CouncilModelResolution(
        requested_provider=provider, requested_model=model,
        resolved_provider=provider, resolved_model=model, resolution_status=status)


def _step(session):
    return json.dumps({"type": "step_start", "sessionID": session,
                       "part": {"sessionID": session, "type": "step-start"}})


def _text(session, text="DONE output"):
    return json.dumps({"type": "text", "sessionID": session,
                       "part": {"sessionID": session, "type": "text", "text": text}})


def _envelope(session, provider="framewharf", model="qwen4-max", request_id=None):
    obj = {"type": "result", "session_id": session, "provider": provider, "model": model}
    if request_id is not None:
        obj["request_id"] = request_id
    return json.dumps(obj)


def _error(session, name="UnknownError", ref="audit-native-cause"):
    return json.dumps({"type": "error", "sessionID": session,
                       "error": {"name": name, "data": {"ref": ref}}})


class _FakeProc:
    def __init__(self, returncode=0):
        self.pid = 424242
        self.returncode = returncode
        self.stdout = None
        self.stderr = None

    def wait(self, timeout=None):
        return self.returncode


def _run_broker(stdout_text, returncode=0, timed_out=False, events=None,
                request_id=REAL_REQUEST, resolution=None, risk="high", dev="high",
                agent="ope", timeout_kind=""):
    events = events if events is not None else []
    resolution = resolution or _resolution()
    real_finalize = srv._council_finalize_model_resolution

    def spy_finalize(*a, **k):
        events.append(("finalize", k.get("session_id", "")))
        return real_finalize(*a, **k)

    def spy_cleanup(*a, **k):
        events.append(("cleanup", ""))

    proc = _FakeProc(returncode=returncode)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".council").mkdir()
        with (
            mock.patch.object(srv, "_HERE", root),
            mock.patch.object(srv, "_council_agent_command",
                              return_value=["opencode.exe", "run", "--format", "json", "prompt"]),
            mock.patch.object(srv.subprocess, "Popen", return_value=proc),
            mock.patch.object(srv, "_council_communicate_idle",
                              return_value=(stdout_text, "", timed_out, timeout_kind)),
            mock.patch.object(srv, "_council_runtime_set_worker_pid", return_value=None),
            mock.patch.object(srv, "_council_kill_process_tree", return_value=None),
            mock.patch.object(srv, "_council_cleanup_broker_session_async", side_effect=spy_cleanup),
            mock.patch.object(srv, "_council_finalize_model_resolution", side_effect=spy_finalize),
        ):
            result = srv._council_run_agent(
                agent, "prompt", 600, "broker", "", request_id,
                agent + "::" + resolution.resolved_model,
                resolution.resolved_provider, resolution.resolved_model,
                resolution.as_dict(), risk, dev)
    return result, events


class TestR3High1SessionBoundWorkProduct(unittest.TestCase):
    """HIGH-1: attestation AND work product must belong to the SAME session.
    Anchor comes only from TOP-LEVEL session fields of NON-result lines;
    a reply whose text lines carry a foreign session must not be delivered exact."""

    def test_extractor_top_level_only_no_nested_tool_payload(self):
        raw = NL.join([
            json.dumps({"type": "tool_use", "part": {"type": "tool", "state": {"output": {
                "type": "result", "session_id": "ses-foreign", "provider": "framewharf", "model": "qwen4-max"}}}}),
            _step("ses-actual"), _text("ses-actual")])
        self.assertEqual(srv._council_extract_opencode_session_id(raw), "ses-actual")

    def test_extractor_nested_metadata_payload_not_anchor(self):
        raw = NL.join([
            json.dumps({"type": "metadata", "payload": {"type": "result", "session_id": "ses-foreign",
                                                        "provider": "framewharf", "model": "qwen4-max"}}),
            _envelope("ses-foreign"), _step("ses-actual"), _text("ses-actual")])
        self.assertEqual(srv._council_extract_opencode_session_id(raw), "ses-actual")

    def test_mixed_native_sessions_repro_not_exact(self):
        raw = NL.join([_step("ses-foreign"), _envelope("ses-foreign"),
                       _step("ses-actual"), _text("ses-actual", "DONE actual session output")])
        result, _ = _run_broker(raw)
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertFalse(result.get("ok"))
        self.assertNotEqual(result.get("reply"), "DONE actual session output")

    def test_tool_payload_anchor_repro_not_exact(self):
        raw = NL.join([
            json.dumps({"type": "tool_use", "part": {"type": "tool", "state": {"output": {
                "type": "result", "session_id": "ses-foreign", "provider": "framewharf", "model": "qwen4-max"}}}}),
            _envelope("ses-foreign"), _step("ses-actual"), _text("ses-actual", "DONE actual session output")])
        result, _ = _run_broker(raw)
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertFalse(result.get("ok"))

    def test_foreign_text_after_attested_step_repro_not_exact(self):
        raw = NL.join([_step("ses-good"), _envelope("ses-good"),
                       _text("ses-foreign", "DONE foreign output")])
        result, _ = _run_broker(raw)
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertFalse(result.get("ok"))
        self.assertNotEqual(result.get("reply"), "DONE foreign output")

    def test_normal_control_same_session_still_exact(self):
        raw = NL.join([_step("ses-good"), _envelope("ses-good"), _text("ses-good", "DONE output")])
        result, _ = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertEqual(result.get("session_id"), "ses-good")
        self.assertIn("DONE", result.get("reply", ""))

    def test_text_without_session_fields_still_exact_control(self):
        raw = NL.join([_step("ses-good"), _envelope("ses-good"),
                       json.dumps({"type": "text", "part": {"type": "text", "text": "DONE output"}})])
        result, _ = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")


class TestR3Medium1DispatchBoundWatch(unittest.TestCase):
    """MEDIUM-1: the first-identity watch counts only identity belonging to THIS
    dispatch (session matches the running anchor, request_id if present, not
    substituted). Foreign/wrong-request/substituted envelopes keep the deadline
    running. Context-mode high-risk also gets the watch."""

    def _real_child(self, code, risk="high", dev="high", window=1.0, mode="broker",
                    request_id=REAL_REQUEST):
        events = []
        kills = []
        real_finalize = srv._council_finalize_model_resolution

        def spy_finalize(*a, **k):
            events.append(("finalize", k.get("session_id", "")))
            return real_finalize(*a, **k)

        def spy_cleanup(*a, **k):
            events.append(("cleanup", ""))

        def real_kill(pid):
            kills.append(pid)
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)

        cmd = [sys.executable, "-c", code]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".council").mkdir()
            with (
                mock.patch.object(srv, "_HERE", root),
                mock.patch.object(srv, "_council_agent_command", return_value=cmd),
                mock.patch.object(srv, "_council_runtime_set_worker_pid", return_value=None),
                mock.patch.object(srv, "_council_kill_process_tree", side_effect=real_kill),
                mock.patch.object(srv, "_council_cleanup_broker_session_async", side_effect=spy_cleanup),
                mock.patch.object(srv, "_council_finalize_model_resolution", side_effect=spy_finalize),
                mock.patch.object(srv, "_COUNCIL_FIRST_IDENTITY_WINDOW_SEC", window),
                mock.patch.object(srv, "_council_attest_capability", return_value={"capable": True}),
                # LOW-1 (r4): enable the REAL context capability so mode="context"
                # runs the context branch instead of silently downgrading to broker.
                mock.patch.object(srv, "_council_supports_mode", return_value=True),
                mock.patch.object(srv, "_council_get_context", return_value=None),
                mock.patch.object(srv, "_council_set_context", return_value={"turns": 1}),
            ):
                t0 = time.monotonic()
                result = srv._council_run_agent(
                    "ope", "prompt", 600, mode, "", request_id,
                    "ope::framewharf/qwen4-max", "framewharf", "framewharf/qwen4-max",
                    _resolution().as_dict(), risk, dev)
                elapsed = time.monotonic() - t0
        return result, events, kills, elapsed

    def _emit_code(self, lines, sleep_after=20):
        parts = ["import time,sys"]
        for ln in lines:
            esc = ln.replace("\\", "\\\\").replace('"', '\\"')
            parts.append('print("' + esc + '",flush=True)')
        parts.append("time.sleep(" + str(sleep_after) + ")")
        parts.append('print("WORKLOAD_FINISHED",flush=True)')
        return ";".join(parts)

    def test_foreign_envelope_does_not_stop_watch(self):
        code = self._emit_code([_step("ses-actual"), _envelope("ses-foreign")])
        result, events, kills, elapsed = self._real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertLess(elapsed, 15)
        self.assertTrue(kills)

    def test_wrong_request_envelope_does_not_stop_watch(self):
        code = self._emit_code([_step("ses-actual"), _envelope("ses-actual", request_id="run-foreign")])
        result, events, kills, elapsed = self._real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertTrue(kills)

    def test_substituted_model_envelope_does_not_stop_watch(self):
        code = self._emit_code([_step("ses-actual"), _envelope("ses-actual", model="other-model")])
        result, events, kills, elapsed = self._real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertTrue(kills)

    def test_valid_late_identity_within_window_still_exact(self):
        code = self._emit_code([_step("ses-actual"), _envelope("ses-actual"),
                                _text("ses-actual", "DONE output")], sleep_after=0)
        result, events, kills, elapsed = self._real_child(code, window=5.0)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertFalse(kills)

    def test_low_risk_no_watch_unchanged(self):
        code = self._emit_code([_step("ses-actual"), _text("ses-actual", "DONE output")], sleep_after=0)
        result, events, kills, elapsed = self._real_child(code, risk="low", dev="low", window=1.0)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertFalse(kills)

    def test_context_mode_high_risk_no_identity_stopped(self):
        # LOW-1 (r4): the context fixture enables the REAL context capability
        # (supports_mode True in _real_child), so this runs the context branch,
        # not a silent broker downgrade. A real context turn never invokes the
        # broker-session cleanup.
        code = self._emit_code([_step("ses-actual")])
        result, events, kills, elapsed = self._real_child(code, window=1.0, mode="context")
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertTrue(kills)
        self.assertNotIn(("cleanup", ""), events)


class TestR3Medium2NativeErrorPrecedence(unittest.TestCase):
    """MEDIUM-2: when finalize already identified a native harness error, the
    no_identity branch must NOT overwrite it as the primary error_name."""

    def test_native_error_before_deadline_keeps_native_label(self):
        raw = _error("ses-good", "UnknownError", "audit-native-cause")
        result, _ = _run_broker(raw, timed_out=True, timeout_kind="no_identity")
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_ERROR:UnknownError:audit-native-cause")
        self.assertNotEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")

    def test_no_native_error_still_no_identity(self):
        raw = _step("ses-good")
        result, _ = _run_broker(raw, timed_out=True, timeout_kind="no_identity")
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")

    def test_timeout_native_error_keeps_label_r1_behavior(self):
        raw = _error("ses-good", "UnknownError", "audit-error")
        result, _ = _run_broker(raw, timed_out=True, timeout_kind="idle")
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error"), "timeout")
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_ERROR:UnknownError:audit-error")


if __name__ == "__main__":
    unittest.main()