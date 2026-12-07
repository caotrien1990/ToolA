"""CMU round-5 fixer tests (audit r4 findings HIGH-1, MEDIUM-1).

Invariant I  (HIGH-1): EVERY session identifier on a native record -- top-level
             sessionID/sessionId/session_id AND part.sessionID (direct native
             metadata, measured 295/295 consistent in the real corpus) -- must
             agree with the established anchor. Any contradiction anywhere in
             the stream is fail-closed; a record with contradictory identifiers
             never seeds the anchor.
Invariant II (MEDIUM-1): identity state is REVOCABLE. Each watch cycle
             re-evaluates ALL evidence; a foreign session or conflicting
             identity appearing AFTER a valid identity revokes first-identity-
             seen, the deadline keeps counting and kills bounded.
Each mechanism test is RED by behavioral ASSERTION on post-r4 and GREEN after
the r5 edit. LOW-1 (r4 test order) is fixed in the r4 file itself.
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


def _step(session, part_session=None):
    ps = session if part_session is None else part_session
    return json.dumps({"type": "step_start", "sessionID": session,
                       "part": {"sessionID": ps, "type": "step-start"}})


def _text(session, text="DONE output", part_session=None, no_top=False):
    ps = session if part_session is None else part_session
    obj = {"type": "text", "part": {"sessionID": ps, "type": "text", "text": text}}
    if not no_top:
        obj["sessionID"] = session
    return json.dumps(obj)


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


def _run_broker(stdout_text, returncode=0, timed_out=False, timeout_kind="",
                request_id=REAL_REQUEST, resolution=None, risk="high", dev="high"):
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
                              return_value=(stdout_text, "", timed_out, timeout_kind)),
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


def _real_child(code, window=1.0, request_id=REAL_REQUEST, risk="high", dev="high"):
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
                _resolution().as_dict(), risk, dev)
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


class TestR5High1PartSessionConsistency(unittest.TestCase):
    """HIGH-1: part.sessionID is direct native metadata (census: every real
    record with a part carries part.sessionID equal to the top-level session).
    It must agree with the anchor; contradiction anywhere is fail-closed."""

    def test_extractor_skips_self_contradictory_record(self):
        raw = NL.join([_step("ses-a", part_session="ses-b"), _step("ses-c")])
        self.assertEqual(srv._council_extract_opencode_session_id(raw), "ses-c")

    def test_extractor_contradictory_only_yields_no_anchor(self):
        raw = _step("ses-a", part_session="ses-b")
        self.assertEqual(srv._council_extract_opencode_session_id(raw), "")

    def test_extractor_consistent_part_still_seeds(self):
        self.assertEqual(srv._council_extract_opencode_session_id(_step("ses-a")), "ses-a")

    def test_extractor_sessionless_native_record_not_anchor(self):
        # A whitelisted type name with NO session identifier anywhere is a
        # minimal fake: the real corpus carries top-level sessionID on
        # 298/298 native records. It must never seed the anchor.
        fake = json.dumps({"type": "step_start", "part": {"type": "step-start"}})
        self.assertEqual(srv._council_extract_opencode_session_id(fake), "")

    def test_sessionless_native_record_cannot_lift_envelope_exact(self):
        fake = json.dumps({"type": "step_start", "part": {"type": "step-start"}})
        raw = NL.join([fake, _envelope("ses-fake"),
                       json.dumps({"type": "text", "part": {"text": "DONE unbound output"}})])
        result = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertNotEqual(result.get("reply"), "DONE unbound output")

    def test_foreign_checker_catches_part_only_text(self):
        raw = _text("ses-b", "DONE measured", no_top=True)
        self.assertTrue(srv._council_stream_has_foreign_session(raw, "ses-a"))

    def test_foreign_checker_consistent_part_not_foreign(self):
        raw = NL.join([_step("ses-a"), _text("ses-a", "DONE output")])
        self.assertFalse(srv._council_stream_has_foreign_session(raw, "ses-a"))

    def test_auditor_part_repro_rejected(self):
        # step_start top A / part B + envelope A + text part B (no top-level).
        # The contradictory record never seeds an anchor, so the envelope has
        # nothing to attest against: fail-closed (CMU at the attestation gate),
        # never exact, never the foreign reply.
        raw = NL.join([_step("ses-a", part_session="ses-b"), _envelope("ses-a"),
                       _text("ses-b", "DONE measured", no_top=True)])
        result = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertNotEqual(result.get("reply"), "DONE measured")
        self.assertTrue(result.get("error_name"))

    def test_minimal_fake_record_variant_rejected(self):
        # Minimal record: only the native type name + a fake top-level session,
        # then a part-bearing text of another session. The part contradiction
        # must fail closed even though the top-level anchor looks native.
        fake = json.dumps({"type": "step_start", "sessionID": "ses-a"})
        raw = NL.join([fake, _envelope("ses-a"),
                       _text("ses-b", "DONE measured", no_top=True)])
        result = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertNotEqual(result.get("reply"), "DONE measured")

    def test_control_consistent_part_still_exact(self):
        raw = NL.join([_step("ses-a"), _envelope("ses-a"), _text("ses-a", "DONE output")])
        result = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertEqual(result.get("session_id"), "ses-a")

    def test_control_sessionless_text_still_compatible(self):
        raw = NL.join([_step("ses-a"), _envelope("ses-a"),
                       json.dumps({"type": "text", "part": {"type": "text", "text": "DONE output"}})])
        result = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")


class TestR5Medium1RevocableIdentity(unittest.TestCase):
    """MEDIUM-1: contradictory evidence appearing AFTER a valid identity
    revokes first-identity-seen; the bounded deadline kills before the
    workload completes. Final-gate labels stay as they are."""

    def test_late_foreign_native_session_revokes_and_kills(self):
        # Auditor production repro (shortened window): anchor A + identity A,
        # then native session B; workload would finish at ~61s.
        late = _step("ses-other")
        tail = ("time.sleep(0.3);print(\"" + late.replace("\\", "\\\\").replace('"', '\\"') +
                "\",flush=True);time.sleep(61.2);print(\"WORKLOAD_FINISHED\",flush=True)")
        code = _emit([_step("ses-good"), _envelope("ses-good")], tail=tail)
        result, kills, elapsed, calls = _real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertTrue(kills)
        self.assertLess(elapsed, 15)
        # Revocation trace: an early cycle saw the valid identity, a later
        # cycle (after the foreign native record) must evaluate False.
        self.assertTrue(any(v for _, v in calls))
        self.assertTrue(any(("ses-other" in t and not v) for t, v in calls))

    def test_late_conflicting_identity_revokes_and_kills(self):
        late = _envelope("ses-good", provider="other", model="other")
        tail = ("time.sleep(0.3);print(\"" + late.replace("\\", "\\\\").replace('"', '\\"') +
                "\",flush=True);time.sleep(61.2);print(\"WORKLOAD_FINISHED\",flush=True)")
        code = _emit([_step("ses-good"), _envelope("ses-good")], tail=tail)
        result, kills, elapsed, calls = _real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertTrue(kills)
        self.assertLess(elapsed, 15)
        self.assertTrue(any(v for _, v in calls))
        self.assertTrue(any(("\"provider\": \"other\"" in t and not v) for t, v in calls))

    def test_valid_stream_no_revocation_control(self):
        code = _emit([_step("ses-good"), _envelope("ses-good"), _text("ses-good", "DONE output")],
                     tail="time.sleep(1.5);print(\"WORKLOAD_FINISHED\",flush=True)")
        result, kills, elapsed, calls = _real_child(code, window=1.0)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertFalse(kills)

    def test_no_identity_control_still_killed(self):
        code = _emit([_step("ses-actual")], tail="time.sleep(20);print(\"WORKLOAD_FINISHED\",flush=True)")
        result, kills, elapsed, calls = _real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertTrue(kills)


if __name__ == "__main__":
    unittest.main()