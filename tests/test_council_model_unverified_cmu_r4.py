"""CMU round-4 fixer tests (audit r3 findings HIGH-1, MEDIUM-1, MEDIUM-2, LOW-1).

Root mechanism: the session anchor / first-identity watch / context binding must
be governed by a POSITIVE whitelist invariant, not per-repro blacklists.
  HIGH-1  anchor seeds ONLY from measured native opencode event types.
  MEDIUM-1 first-identity counts ONLY when a known anchor exists AND matches.
  MEDIUM-2 context anchor prefers the expected resume session; the context
           writer persists ONLY after finalize + foreign-session validation.
  LOW-1   context fixtures enable the real context capability (no broker downgrade).
Each mechanism test is RED by behavioral ASSERTION on post-r3 code (no setup
crash) and GREEN after the r4 edit. Positive controls keep closed r1/r2/r3 gates.
The native-event whitelist below was MEASURED from real raw logs
(.council/live_raw_ope_*.log): step_start, step_finish, tool_use, text, error.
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
REAL_REQUEST = "run-064cb93a-ea8e-4364-9b2a-ec7c7fbdd500"
# Measured native opencode stream event types carrying a top-level sessionID.
NATIVE_TYPES = ("step_start", "step_finish", "tool_use", "text", "error")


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


def _run_context(stdout_text, resume_id="", returncode=0, timed_out=False,
                 timeout_kind="", request_id=REAL_REQUEST, risk="high", dev="high",
                 resolution=None, window=0.7):
    """Real context capability enabled (LOW-1): supports_mode True, get_context
    returns the expected resume session, set_context is a persistence spy."""
    resolution = resolution or _resolution()
    persist = []
    events = []
    cmdargs = []
    real_finalize = srv._council_finalize_model_resolution

    def spy_finalize(*a, **k):
        events.append(("finalize", k.get("session_id", "")))
        return real_finalize(*a, **k)

    def spy_cleanup(*a, **k):
        events.append(("cleanup", ""))

    def spy_set(*a, **k):
        persist.append({"args": a, "kwargs": k})
        return {"turns": 1}

    def command(*a, **k):
        cmdargs.append({kk: str(vv) for kk, vv in k.items()})
        return ["opencode.exe", "run", "--format", "json", "prompt"]

    proc = _FakeProc(returncode=returncode)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".council").mkdir()
        with (
            mock.patch.object(srv, "_HERE", root),
            mock.patch.object(srv, "_council_agent_command", side_effect=command),
            mock.patch.object(srv.subprocess, "Popen", return_value=proc),
            mock.patch.object(srv, "_council_communicate_idle",
                              return_value=(stdout_text, "", timed_out, timeout_kind)),
            mock.patch.object(srv, "_council_runtime_set_worker_pid", return_value=None),
            mock.patch.object(srv, "_council_kill_process_tree", return_value=None),
            mock.patch.object(srv, "_council_cleanup_broker_session_async", side_effect=spy_cleanup),
            mock.patch.object(srv, "_council_finalize_model_resolution", side_effect=spy_finalize),
            mock.patch.object(srv, "_council_supports_mode", return_value=True),
            mock.patch.object(srv, "_council_attest_capability", return_value={"capable": True}),
            mock.patch.object(srv, "_council_get_context",
                              return_value=({"session_id": resume_id} if resume_id else None)),
            mock.patch.object(srv, "_council_set_context", side_effect=spy_set),
            mock.patch.object(srv, "_COUNCIL_FIRST_IDENTITY_WINDOW_SEC", window),
        ):
            result = srv._council_run_agent(
                "ope", "prompt", 600, "context", str(root), request_id,
                "ope::" + resolution.resolved_model,
                resolution.resolved_provider, resolution.resolved_model,
                resolution.as_dict(), risk, dev)
    return result, persist, events, cmdargs


class TestR4High1NativeEventWhitelist(unittest.TestCase):
    """HIGH-1: the anchor seeds ONLY from a measured native event type with a
    top-level session field. Arbitrary JSON (bare / metadata / unknown type)
    must NOT create an anchor, so it can never lift unbound output to exact."""

    def test_bare_session_json_not_anchor(self):
        self.assertEqual(srv._council_extract_opencode_session_id('{"session_id":"ses-fake"}'), "")

    def test_metadata_type_not_anchor(self):
        raw = '{"type":"metadata","session_id":"ses-fake"}'
        self.assertEqual(srv._council_extract_opencode_session_id(raw), "")

    def test_unknown_type_not_anchor(self):
        raw = '{"type":"step","sessionID":"oc-x"}'
        self.assertEqual(srv._council_extract_opencode_session_id(raw), "")

    def test_bare_json_repro_not_exact(self):
        raw = NL.join(['{"session_id":"ses-fake"}', _envelope("ses-fake"),
                       json.dumps({"type": "text", "part": {"text": "DONE unbound output"}})])
        result, _ = _run_broker(raw)
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertFalse(result.get("ok"))
        self.assertNotEqual(result.get("reply"), "DONE unbound output")

    def test_metadata_repro_not_exact(self):
        raw = NL.join(['{"type":"metadata","session_id":"ses-fake"}', _envelope("ses-fake"),
                       json.dumps({"type": "text", "part": {"text": "DONE unbound output"}})])
        result, _ = _run_broker(raw)
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertFalse(result.get("ok"))

    def test_step_start_control_still_exact(self):
        raw = NL.join([_step("ses-good"), _envelope("ses-good"),
                       json.dumps({"type": "text", "part": {"text": "DONE unbound output"}})])
        result, _ = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertEqual(result.get("session_id"), "ses-good")

    def test_each_measured_native_type_seeds_anchor(self):
        for t in NATIVE_TYPES:
            raw = json.dumps({"type": t, "sessionID": "ses-native"})
            self.assertEqual(srv._council_extract_opencode_session_id(raw), "ses-native", t)

    def test_result_envelope_never_seeds_anchor(self):
        self.assertEqual(srv._council_extract_opencode_session_id(_envelope("ses-foreign")), "")

    def test_nested_payload_not_anchor(self):
        raw = json.dumps({"type": "tool_use", "part": {"state": {"output": {
            "type": "result", "session_id": "ses-foreign"}}}})
        self.assertEqual(srv._council_extract_opencode_session_id(raw), "")


class TestR4Medium1AnchorRequiredWatch(unittest.TestCase):
    """MEDIUM-1: first-identity counts ONLY when a known anchor exists AND the
    envelope matches it. An envelope arriving before any native anchor does NOT
    stop the bounded watch; a late/mismatched anchor re-validates and kills."""

    def _real_child(self, code, risk="high", dev="high", window=1.0, mode="broker",
                    request_id=REAL_REQUEST, resume=None):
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
                mock.patch.object(srv, "_council_attest_capability", return_value={"capable": True}),
                mock.patch.object(srv, "_council_supports_mode", return_value=True),
                mock.patch.object(srv, "_council_get_context",
                                  return_value=({"session_id": resume} if resume else None)),
                mock.patch.object(srv, "_COUNCIL_FIRST_IDENTITY_WINDOW_SEC", window),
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

    def test_envelope_before_anchor_does_not_stop_watch(self):
        # Auditor production-window repro: envelope ses-foreign first (no native
        # anchor yet), real anchor ses-actual only AFTER the deadline.
        code = self._emit_code([_envelope("ses-foreign")], sleep_after=20)
        code = code.replace('print("WORKLOAD_FINISHED",flush=True)',
                            'print("' + _step("ses-actual").replace('"', '\\"') + '",flush=True);print("WORKLOAD_FINISHED",flush=True)')
        result, events, kills, elapsed = self._real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertLess(elapsed, 15)
        self.assertTrue(kills)

    def test_envelope_then_matching_anchor_within_window_exact(self):
        # LOW-1 (r5): the envelope is emitted BEFORE the native anchor, and the
        # raw-stream trace below proves that order (the r4 version emitted the
        # anchor first, so it never exercised the envelope-first scenario).
        env_line = _envelope("ses-good")
        step_line = _step("ses-good")
        code = self._emit_code([env_line, step_line], sleep_after=1.5)
        code = code.replace('print("WORKLOAD_FINISHED",flush=True)',
                            'print("' + _text("ses-good", "DONE output").replace('"', '\\"') + '",flush=True);print("WORKLOAD_FINISHED",flush=True)')
        result, events, kills, elapsed = self._real_child(code, window=1.0)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertFalse(kills)
        raw = result.get("raw_preview", "")
        self.assertIn(env_line, raw)
        self.assertIn(step_line, raw)
        self.assertLess(raw.index(env_line), raw.index(step_line))

    def test_no_envelope_no_identity_killed_control(self):
        code = self._emit_code([_step("ses-actual")], sleep_after=20)
        result, events, kills, elapsed = self._real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertTrue(kills)

    def test_foreign_envelope_with_anchor_killed_control(self):
        code = self._emit_code([_step("ses-actual"), _envelope("ses-foreign")], sleep_after=20)
        result, events, kills, elapsed = self._real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertTrue(kills)


class TestR4Medium2ContextExpectedSession(unittest.TestCase):
    """MEDIUM-2: context anchor prefers the expected resume session; a stream
    differing from expected is fail-closed MISMATCH; the context writer persists
    ONLY after finalize + validation (never a foreign reply/session)."""

    def test_context_resume_expected_foreign_stream_rejected(self):
        # A stream entirely in ses-foreign while the dispatch EXPECTED ses-expected:
        # the envelope cannot attest to the expected anchor, so the turn is
        # fail-closed (not exact, ok False) and NOTHING foreign is persisted.
        # The anchor prefers the expected session (resume_id stays ses-expected).
        raw = NL.join([_step("ses-foreign"), _envelope("ses-foreign"),
                       _text("ses-foreign", "DONE ses-foreign")])
        result, persist, events, cmdargs = _run_context(raw, resume_id="ses-expected")
        self.assertFalse(result.get("ok"))
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertTrue(result.get("error_name"))
        self.assertNotEqual(result.get("reply"), "DONE ses-foreign")
        self.assertEqual(persist, [])
        self.assertEqual(cmdargs[0].get("resume_id"), "ses-expected")

    def test_context_mixed_session_no_premature_persist(self):
        raw = NL.join([_step("ses-good"), _envelope("ses-good"),
                       _text("ses-foreign", "DONE ses-foreign")])
        result, persist, events, cmdargs = _run_context(raw, resume_id="ses-good")
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_WORK_PRODUCT_SESSION_MISMATCH")
        self.assertEqual(persist, [])

    def test_context_valid_same_session_persists_after_validation(self):
        raw = NL.join([_step("ses-good"), _envelope("ses-good"),
                       _text("ses-good", "DONE ses-good")])
        result, persist, events, cmdargs = _run_context(raw, resume_id="ses-good")
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertEqual(len(persist), 1)
        self.assertEqual(persist[0]["args"][2], "ses-good")
        self.assertNotIn("foreign", persist[0]["kwargs"].get("last_reply", ""))

    def test_context_mode_no_broker_cleanup(self):
        raw = _step("ses-actual")
        result, persist, events, cmdargs = _run_context(
            raw, resume_id="", timed_out=True, timeout_kind="no_identity")
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotIn(("cleanup", ""), events)
        self.assertEqual(persist, [])


if __name__ == "__main__":
    unittest.main()