"""CMU round-2 fixer tests (audit r1 findings HIGH-1, HIGH-2, MEDIUM-1/2/3).

Each mechanism test is RED on post-r1 code and GREEN after the r2 edit.
Positive controls keep the r1 gates and the 167-test suite unchanged.
Fixtures reuse the measured r1 envelopes (session ses_dc6a5dc76ffe2ie5LpL7FVibDZ)
and the auditor repro shapes (result ses-foreign + step/text ses-actual;
nvidia/minimaxai/minimax-m3.1-flash; openrouter/minimax/minimax-m3.1-flash).
"""
import asyncio
import json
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


def _text(session, text="DONE worker output"):
    return json.dumps({"type": "text", "sessionID": session,
                       "part": {"sessionID": session, "type": "text", "text": text}})


def _envelope(session, provider="framewharf", model="qwen4-max", request_id=None):
    obj = {"type": "result", "session_id": session, "provider": provider, "model": model}
    if request_id is not None:
        obj["request_id"] = request_id
    return json.dumps(obj)


def _normal_raw(session=REAL_SESSION):
    return NL.join([_step(session), _envelope(session), _text(session)])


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
                agent="ope", communicate=None):
    events = events if events is not None else []
    resolution = resolution or _resolution()
    real_finalize = srv._council_finalize_model_resolution

    def spy_finalize(*a, **k):
        events.append(("finalize", k.get("session_id", "")))
        return real_finalize(*a, **k)

    def spy_cleanup(*a, **k):
        events.append(("cleanup", ""))

    proc = _FakeProc(returncode=returncode)
    comm = communicate or mock.patch.object(
        srv, "_council_communicate_idle",
        return_value=(stdout_text, "", timed_out, "idle" if timed_out else ""))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".council").mkdir()
        with (
            mock.patch.object(srv, "_HERE", root),
            mock.patch.object(srv, "_council_agent_command",
                              return_value=["opencode.exe", "run", "--format", "json", "prompt"]),
            mock.patch.object(srv.subprocess, "Popen", return_value=proc),
            comm,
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


class TestR2High1ConflictEvidence(unittest.TestCase):
    """HIGH-1: a second, DIFFERENT identity for one session must reach the broker
    as conflict evidence; the runner must reject, never attest exact."""

    def test_two_different_identities_same_session_conflict(self):
        raw = NL.join([_step(REAL_SESSION),
                       _envelope(REAL_SESSION, "framewharf", "qwen4-max"),
                       _envelope(REAL_SESSION, "other", "substituted"),
                       _text(REAL_SESSION)])
        final, error = srv._council_finalize_model_resolution(
            _resolution(), raw, risk_level="high", dev_level="high",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "COUNCIL_MODEL_ATTESTATION_CONFLICT")
        self.assertEqual(final.resolution_status, "unavailable")

    def test_runner_identity_change_sequence_rejected_not_exact(self):
        raw = NL.join([_step(REAL_SESSION),
                       _envelope(REAL_SESSION, "framewharf", "qwen4-max"),
                       _envelope(REAL_SESSION, "other", "substituted"),
                       _text(REAL_SESSION, "DONE after native identity changed")])
        result, events = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_ATTESTATION_CONFLICT")
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertEqual(result.get("reply"), "")
        self.assertEqual([name for name, _ in events], ["finalize", "cleanup"])

    def test_runner_same_identity_repeated_stays_exact(self):
        raw = NL.join([_step(REAL_SESSION),
                       _envelope(REAL_SESSION), _envelope(REAL_SESSION),
                       _text(REAL_SESSION)])
        result, _ = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")


class TestR2High2IndependentAnchor(unittest.TestCase):
    """HIGH-2: the session anchor must come from NON-result lines only; a result
    envelope can never seed the anchor that verifies itself."""

    def test_extractor_ignores_result_envelope(self):
        raw = NL.join([_envelope("ses-foreign"), _step("ses-actual"), _text("ses-actual")])
        self.assertEqual(srv._council_extract_opencode_session_id(raw), "ses-actual")

    def test_extractor_result_only_yields_no_anchor(self):
        self.assertEqual(srv._council_extract_opencode_session_id(_envelope("ses-foreign")), "")

    def test_extractor_non_result_session_still_found(self):
        raw = NL.join([_step("ses-X"), _envelope("ses-X"), _text("ses-X")])
        self.assertEqual(srv._council_extract_opencode_session_id(raw), "ses-X")

    def test_auditor_foreign_result_repro_rejected(self):
        raw = NL.join([_envelope("ses-foreign"),
                       _step("ses-actual"),
                       _text("ses-actual", "DONE actual session output")])
        result, events = _run_broker(raw)
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertFalse(result.get("ok"))
        self.assertNotEqual(result.get("session_id"), "ses-foreign")
        self.assertEqual(events[0][1], "ses-actual")

    def test_result_only_no_anchor_fail_closed(self):
        result, events = _run_broker(_envelope(REAL_SESSION))
        self.assertNotEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertFalse(result.get("ok"))
        self.assertEqual(events[0][1], "")

    def test_normal_control_step_then_result_still_exact(self):
        result, events = _run_broker(_normal_raw())
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertEqual(events[0][1], REAL_SESSION)
        self.assertEqual(result.get("session_id"), REAL_SESSION)


class TestR2Medium1BoundedFirstIdentity(unittest.TestCase):
    """MEDIUM-1: a high-risk attest route that emits no native identity within a
    bounded window is stopped early with a distinct label; low-risk is untouched."""

    def test_bounded_constant_declared(self):
        self.assertTrue(hasattr(srv, "_COUNCIL_FIRST_IDENTITY_WINDOW_SEC"))
        self.assertGreater(srv._COUNCIL_FIRST_IDENTITY_WINDOW_SEC, 0)

    def _real_child(self, code, risk="high", dev="high", resolution=None, window=None):
        resolution = resolution or _resolution()
        events = []
        real_finalize = srv._council_finalize_model_resolution

        def spy_finalize(*a, **k):
            events.append(("finalize", k.get("session_id", "")))
            return real_finalize(*a, **k)

        def spy_cleanup(*a, **k):
            events.append(("cleanup", ""))

        kills = []
        cmd = [sys.executable, "-c", code]
        win = window if window is not None else srv._COUNCIL_FIRST_IDENTITY_WINDOW_SEC
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".council").mkdir()
            with (
                mock.patch.object(srv, "_HERE", root),
                mock.patch.object(srv, "_council_agent_command", return_value=cmd),
                mock.patch.object(srv, "_council_runtime_set_worker_pid", return_value=None),
                mock.patch.object(srv, "_council_kill_process_tree",
                                  side_effect=lambda pid: (kills.append(pid), srv.subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], stdout=srv.subprocess.DEVNULL, stderr=srv.subprocess.DEVNULL, stdin=srv.subprocess.DEVNULL))),
                mock.patch.object(srv, "_council_cleanup_broker_session_async", side_effect=spy_cleanup),
                mock.patch.object(srv, "_council_finalize_model_resolution", side_effect=spy_finalize),
                mock.patch.object(srv, "_COUNCIL_FIRST_IDENTITY_WINDOW_SEC", win),
            ):
                t0 = time.monotonic()
                result = srv._council_run_agent(
                    "ope", "prompt", 600, "broker", "", REAL_REQUEST,
                    "ope::framewharf/qwen4-max", "framewharf", "framewharf/qwen4-max",
                    resolution.as_dict(), risk, dev)
                elapsed = time.monotonic() - t0
        return result, events, kills, elapsed

    def test_no_identity_child_stopped_bounded(self):
        code = ("import time,sys;"
                "print('WORKLOAD_STARTED_NO_IDENTITY',flush=True);"
                "time.sleep(30);"
                "print('WORKLOAD_FINISHED',flush=True)")
        result, events, kills, elapsed = self._real_child(code, window=1.0)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_NO_IDENTITY")
        self.assertNotEqual(result.get("error_name"), "COUNCIL_MODEL_UNVERIFIED")
        self.assertNotIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertLess(elapsed, 15)
        self.assertTrue(kills)
        self.assertEqual([name for name, _ in events], ["finalize", "cleanup"])

    def test_late_identity_within_window_still_runs(self):
        env = _envelope(REAL_SESSION).replace('"', '\\"')
        step = _step(REAL_SESSION).replace('"', '\\"')
        txt = _text(REAL_SESSION).replace('"', '\\"')
        code = ("import time,sys;"
                "time.sleep(0.3);"
                'print("' + step + '",flush=True);'
                'print("' + env + '",flush=True);'
                'print("' + txt + '",flush=True)')
        result, events, kills, elapsed = self._real_child(code, window=5.0)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")
        self.assertFalse(kills)

    def test_low_risk_no_identity_not_stopped(self):
        code = ("import time,sys;"
                "print('WORKLOAD_STARTED_NO_IDENTITY',flush=True);"
                "time.sleep(0.2);"
                "print('WORKLOAD_FINISHED',flush=True)")
        result, events, kills, elapsed = self._real_child(code, risk="low", dev="low", window=1.0)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertIn("WORKLOAD_FINISHED", result.get("raw_preview", ""))
        self.assertFalse(kills)
        self.assertEqual(result.get("error_name"), "")


class TestR2Medium2SyncCapability(unittest.TestCase):
    """MEDIUM-2: the capability admission must sit on the common enqueue path so
    BOTH sync and async dispatch are blocked; capable routes pass both ways."""

    HIGH_TEXT = "RISK_LEVEL: high" + NL + "DEV_LEVEL: high" + NL + "Do the bounded fix."

    def _enqueue(self, target, text, provider, model, capable):
        async def go():
            with (
                mock.patch.object(srv, "_council_valid_models", return_value=None),
                mock.patch.object(srv, "_council_requested_model", return_value=(provider, model)),
                mock.patch.object(srv, "_council_attest_capability",
                                  return_value={"capable": capable, "reason": "adapter_installed" if capable else "no_attest_emitter_format"}),
                mock.patch.object(srv, "_council_schedule_queue_drain", return_value=None),
                mock.patch.object(srv, "_qnight_start_background", return_value=None),
            ):
                return await srv._council_enqueue_or_run(
                    target, "user", text, 30, "broker", "", queue=False,
                    queue_wait_timeout_sec=2, provider=provider, model=model)
        return asyncio.run(go())

    def test_sync_enqueue_high_risk_no_adapter_blocked(self):
        result = self._enqueue("clau", self.HIGH_TEXT, "claude", "claude-opus-5", capable=False)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_ATTEST_UNSUPPORTED")

    def test_sync_enqueue_capable_high_risk_admitted(self):
        result = self._enqueue("ope", self.HIGH_TEXT, "framewharf", "framewharf/qwen4-max", capable=True)
        self.assertNotEqual(result.get("error_name"), "COUNCIL_MODEL_ATTEST_UNSUPPORTED")

    def test_async_preack_still_blocks(self):
        with (
            mock.patch.object(srv, "_council_valid_models", return_value=None),
            mock.patch.object(srv, "_council_requested_model", return_value=("claude", "claude-opus-5")),
            mock.patch.object(srv, "_council_attest_capability",
                              return_value={"capable": False, "reason": "no_attest_emitter_format"}),
        ):
            blocked = srv._council_preack_resolution_error("clau", self.HIGH_TEXT, "claude", "claude-opus-5")
        self.assertIsNotNone(blocked)
        self.assertEqual(blocked.get("error_name"), "COUNCIL_MODEL_ATTEST_UNSUPPORTED")

    def test_low_risk_enqueue_not_blocked(self):
        low = "RISK_LEVEL: low" + NL + "DEV_LEVEL: low" + NL + "Do the bounded fix."
        result = self._enqueue("clau", low, "claude", "claude-opus-5", capable=False)
        self.assertNotEqual(result.get("error_name"), "COUNCIL_MODEL_ATTEST_UNSUPPORTED")


class TestR2Medium3NamespacedModel(unittest.TestCase):
    """MEDIUM-3: a namespaced catalog model id must not have its namespace read as
    a provider; provider is compared on its own field, model on bare/qualified form."""

    def _finalize(self, provider, requested, native_modelID, observed_provider=None):
        raw = NL.join([_step(REAL_SESSION),
                       _envelope(REAL_SESSION, observed_provider if observed_provider is not None else provider, native_modelID),
                       _text(REAL_SESSION)])
        return srv._council_finalize_model_resolution(
            _resolution(provider=provider, model=requested), raw,
            risk_level="high", dev_level="high",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)

    def test_nvidia_namespaced_exact(self):
        final, error = self._finalize("nvidia", "nvidia/minimaxai/minimax-m3.1-flash", "minimaxai/minimax-m3.1-flash")
        self.assertEqual(error, "")
        self.assertEqual(final.resolution_status, "exact")

    def test_openrouter_namespaced_exact(self):
        final, error = self._finalize("openrouter", "openrouter/minimax/minimax-m3.1-flash", "minimax/minimax-m3.1-flash")
        self.assertEqual(error, "")
        self.assertEqual(final.resolution_status, "exact")

    def test_framewharf_bare_still_exact(self):
        final, error = self._finalize("framewharf", "framewharf/qwen4-max", "qwen4-max")
        self.assertEqual(error, "")
        self.assertEqual(final.resolution_status, "exact")

    def test_genuine_model_mismatch_still_substituted(self):
        final, error = self._finalize("nvidia", "nvidia/minimaxai/minimax-m3.1-flash", "minimaxai/some-other-model")
        self.assertEqual(error, "COUNCIL_MODEL_SUBSTITUTED")
        self.assertEqual(final.resolution_status, "unavailable")

    def test_genuine_provider_mismatch_still_substituted(self):
        final, error = self._finalize("nvidia", "nvidia/minimaxai/minimax-m3.1-flash",
                                      "minimaxai/minimax-m3.1-flash", observed_provider="impostor")
        self.assertEqual(error, "COUNCIL_MODEL_SUBSTITUTED")

    def test_catalog_contains_namespaced_ids(self):
        # CMU R3 LOW-1: self-contained catalog fixture -- NEVER read the
        # live catalog, so the suite is green on a pure git-archive
        # reconstruction without injecting any live file.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".council" / "ID_MODELS").mkdir(parents=True)
            ids = ("nvidia/minimaxai/minimax-m3.1-flash",
                   "openrouter/minimax/minimax-m3.1-flash",
                   "framewharf/qwen4-max")
            body = "OPENCODE" + NL + NL.join("ID model:" + NL + m for m in ids) + NL
            (root / ".council" / "ID_MODELS" / "OPENCODE.txt").write_text(body, encoding="utf-8")
            with mock.patch.object(srv, "_HERE", root):
                valid = srv._council_valid_models("ope") or []
        self.assertIn("nvidia/minimaxai/minimax-m3.1-flash", valid)
        self.assertIn("openrouter/minimax/minimax-m3.1-flash", valid)
        self.assertIn("framewharf/qwen4-max", valid)


if __name__ == "__main__":
    unittest.main()
