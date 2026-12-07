"""CMU round-6 fixer tests (audit r5 MEDIUM-1: partial identity conflict).

ONE matcher for "what is an identity envelope": _council_envelope_identity
classifies full / partial / none, and BOTH the bounded watch predicate and the
final attestation gate call it. A partial identity that CONTRADICTS the seen
full identity (or the expected route) is conflict evidence -> the watch revokes
first-identity-seen and kills bounded. A partial identity whose present fields
AGREE with the seen identity adds no contradiction -> no revocation, and the
final gate agrees (same compatibility semantics through the same helper).
Each mechanism test is RED by behavioral ASSERTION on post-r5, GREEN after r6.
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
    obj = {"type": "result", "session_id": session}
    if provider is not None:
        obj["provider"] = provider
    if model is not None:
        obj["model"] = model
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


def _run_broker(stdout_text, returncode=0, request_id=REAL_REQUEST, resolution=None,
                risk="high", dev="high"):
    resolution = resolution or _resolution()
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
                              return_value=(stdout_text, "", False, "")),
            mock.patch.object(srv, "_council_runtime_set_worker_pid", return_value=None),
            mock.patch.object(srv, "_council_kill_process_tree", return_value=None),
            mock.patch.object(srv, "_council_cleanup_broker_session_async", return_value=None),
        ):
            result = srv._council_run_agent(
                "ope", "prompt", 600, "broker", "", request_id,
                "ope::" + resolution.resolved_model,
                resolution.resolved_provider, resolution.resolved_model,
                resolution.as_dict(), risk, dev)
    return result


def _real_child(code, window=1.0, request_id=REAL_REQUEST):
    kills = []
    calls = []
    real_watch = srv._council_first_identity_seen

    def spy_watch(text, **kw):
        v = real_watch(text, **kw)
        calls.append((text, v))
        return v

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
            mock.patch.object(srv, "_council_cleanup_broker_session_async", return_value=None),
            mock.patch.object(srv, "_council_attest_capability", return_value={"capable": True}),
            mock.patch.object(srv, "_council_first_identity_seen", side_effect=spy_watch),
            mock.patch.object(srv, "_COUNCIL_FIRST_IDENTITY_WINDOW_SEC", window),
        ):
            t0 = time.monotonic()
            result = srv._council_run_agent(
                "ope", "prompt", 600, "broker", "", request_id,
                "ope::framewharf/qwen4-max", "framewharf", "framewharf/qwen4-max",
                _resolution().as_dict(), "high", "high")
            elapsed = time.monotonic() - t0
    return result, kills, elapsed, calls


def _emit(lines, tail=""):
    parts = ["import time,sys"]
    for ln in lines:
        esc = ln.replace("\\", "\\\\").replace('"', '\\"')
        parts.append('print("' + esc + '",flush=True)')
    if tail:
        parts.append(tail)
    return ";".join(parts)


def _late_tail(late_line, sleep_s=61.2):
    esc = late_line.replace("\\", "\\\\").replace('"', '\\"')
    return ("time.sleep(0.3);print(\"" + esc + "\",flush=True);time.sleep(" + str(sleep_s) +
            ");print(\"WORKLOAD_FINISHED\",flush=True)")


class TestR6OneMatcher(unittest.TestCase):
    """The shared classifier exists and both paths use the SAME definition."""

    def test_helper_classifies_full_partial_none(self):
        full = json.loads(_envelope("ses-a"))
        partial_p = json.loads(_envelope("ses-a", model=None))
        partial_m = json.loads(_envelope("ses-a", provider=None))
        none = json.loads(_envelope("ses-a", provider=None, model=None))
        self.assertEqual(srv._council_envelope_identity(full), ("framewharf", "qwen4-max"))
        self.assertEqual(srv._council_envelope_identity(partial_p), ("framewharf", ""))
        self.assertEqual(srv._council_envelope_identity(partial_m), ("", "qwen4-max"))
        self.assertIsNone(srv._council_envelope_identity(none))

    def test_helper_rejects_non_result_types(self):
        self.assertIsNone(srv._council_envelope_identity(
            {"type": "text", "provider": "p", "model": "m"}))
        self.assertIsNone(srv._council_envelope_identity({"provider": "p", "model": "m"}))

    def test_watch_and_final_gate_agree_on_partial_conflict(self):
        conflict_raw = NL.join([_step("ses-a"), _envelope("ses-a"),
                                _envelope("ses-a", model=None, provider="other")])
        agree_raw = NL.join([_step("ses-a"), _envelope("ses-a"),
                             _envelope("ses-a", model=None)])
        _f, err_c = srv._council_finalize_model_resolution(
            _resolution(), conflict_raw, risk_level="high", dev_level="high",
            request_id=REAL_REQUEST, session_id="ses-a", returncode=0)
        _f, err_a = srv._council_finalize_model_resolution(
            _resolution(), agree_raw, risk_level="high", dev_level="high",
            request_id=REAL_REQUEST, session_id="ses-a", returncode=0)
        watch_c = srv._council_first_identity_seen(
            conflict_raw, expected_provider="framewharf", expected_model="framewharf/qwen4-max",
            expected_request=REAL_REQUEST, expected_session="")
        watch_a = srv._council_first_identity_seen(
            agree_raw, expected_provider="framewharf", expected_model="framewharf/qwen4-max",
            expected_request=REAL_REQUEST, expected_session="")
        self.assertEqual(err_c, "COUNCIL_MODEL_ATTESTATION_CONFLICT")
        self.assertFalse(watch_c)
        self.assertEqual(err_a, "")
        self.assertTrue(watch_a)


class TestR6PartialConflictRevocation(unittest.TestCase):
    """MEDIUM-1: partial identity contradicting the seen identity revokes the
    bounded watch (auditor repro, shortened + production windows)."""

    def test_late_partial_provider_conflict_killed(self):
        late = _envelope("ses-a", model=None, provider="other")
        code = _emit([_step("ses-a"), _envelope("ses-a")], tail=_late_tail(late))
        result, kills, elapsed, calls = _real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertTrue(kills)
        self.assertLess(elapsed, 15)
        self.assertTrue(any(v for _, v in calls))
        self.assertTrue(any(('"provider": "other"' in t and not v) for t, v in calls))

    def test_late_partial_model_conflict_killed(self):
        late = _envelope("ses-a", provider=None, model="other")
        code = _emit([_step("ses-a"), _envelope("ses-a")], tail=_late_tail(late))
        result, kills, elapsed, calls = _real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertTrue(kills)
        self.assertLess(elapsed, 15)

    def test_production_window_partial_conflict_killed(self):
        late = _envelope("ses-a", model=None, provider="other")
        code = _emit([_step("ses-a"), _envelope("ses-a")], tail=_late_tail(late, sleep_s=61.2))
        result, kills, elapsed, calls = _real_child(code, window=60.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertTrue(kills)
        self.assertLess(elapsed, 65)
        self.assertGreaterEqual(elapsed, 55)

    def test_partial_agreeing_provider_no_revocation_exact(self):
        raw = NL.join([_step("ses-a"), _envelope("ses-a"),
                       _envelope("ses-a", model=None), _text("ses-a", "DONE output")])
        result = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertTrue(srv._council_first_identity_seen(
            raw, expected_provider="framewharf", expected_model="framewharf/qwen4-max",
            expected_request=REAL_REQUEST, expected_session=""))

    def test_partial_agreeing_model_no_revocation_exact(self):
        raw = NL.join([_step("ses-a"), _envelope("ses-a"),
                       _envelope("ses-a", provider=None), _text("ses-a", "DONE output")])
        result = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")

    def test_identityless_envelope_no_revocation_control(self):
        raw = NL.join([_step("ses-a"), _envelope("ses-a"),
                       _envelope("ses-a", provider=None, model=None),
                       _text("ses-a", "DONE output")])
        result = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")

    def test_final_gate_full_conflict_unchanged(self):
        raw = NL.join([_step("ses-a"), _envelope("ses-a"),
                       _envelope("ses-a", provider="other", model="other")])
        result = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_ATTESTATION_CONFLICT")
        self.assertEqual(result.get("reply"), "")

    def test_final_gate_partial_conflict_label_unchanged(self):
        raw = NL.join([_step("ses-a"), _envelope("ses-a"),
                       _envelope("ses-a", model=None, provider="other")])
        result = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_ATTESTATION_CONFLICT")
        self.assertEqual(result.get("reply"), "")

    def test_final_gate_substitution_unchanged(self):
        raw = NL.join([_step("ses-a"), _envelope("ses-a", provider="other", model="substituted")])
        result = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_SUBSTITUTED")


if __name__ == "__main__":
    unittest.main()