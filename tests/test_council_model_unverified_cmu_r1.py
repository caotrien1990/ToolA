"""CMU round-1 fixer tests (COUNCIL_MODEL_UNVERIFIED campaign, design a1).

Mechanisms under test (each RED on pre-fix code, GREEN post-fix):
  M1 session-anchored envelope binding in broker mode (attest + runner capture)
  M2 cleanup-after-finalize ordering (race fix)
  M3 harness error label preservation (rc!=0 / native type:error, incl. timeout)
  M4 admission capability check (NOT a blanket unverified block)
  M5 canonicalized observed-vs-requested comparison -> resolution_status exact
Positive controls keep the conflict/substitution/binding gates unchanged.
Real fixtures measured from .council/live_raw_ope_framewharf_qwen4-max.log
(session ses_dc6a5dc76ffe2ie5LpL7FVibDZ, request run-064cb93a-ea8e-4364-9b2a-ec7c7fbdd500)
and the Q3 error envelope (ses_dcab790abffeUWPJ05IM7T4oUH, err_0e318f18).
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import orchestrator_server as srv

NL = chr(10)
REAL_SESSION = "ses_dc6a5dc76ffe2ie5LpL7FVibDZ"
REAL_REQUEST = "run-064cb93a-ea8e-4364-9b2a-ec7c7fbdd500"
Q3_SESSION = "ses_dcab790abffeUWPJ05IM7T4oUH"

# Real measured stdout lines (opencode run --format json), trimmed to identity fields.
REAL_STEP_START = json.dumps({"type": "step_start", "timestamp": 1796258546222, "sessionID": REAL_SESSION,
                              "part": {"id": "prt_2395a4226001C06zT7dy1PfqDq", "messageID": "msg_2395a285b001bvGpTzU23PB6eW",
                                       "sessionID": REAL_SESSION, "type": "step-start"}})
REAL_STEP_FINISH = json.dumps({"type": "step_finish", "timestamp": 1796258549167, "sessionID": REAL_SESSION,
                               "part": {"reason": "stop", "messageID": "msg_2395a285b001bvGpTzU23PB6eW",
                                        "sessionID": REAL_SESSION, "type": "step-finish",
                                        "tokens": {"total": 38983, "input": 38646, "output": 200, "reasoning": 137}}})
REAL_TEXT = json.dumps({"type": "text", "timestamp": 1796259912105, "sessionID": REAL_SESSION,
                        "part": {"messageID": "msg_2396ef8d2001OZIPtjTfoPyPUj", "sessionID": REAL_SESSION,
                                 "type": "text", "text": "DONE worker_output/20261203_074217_ope_132ea9f9.md"}})
# The envelope the fixed plugin emits (native identity from chat.message/chat.params).
EMITTER_ENVELOPE = json.dumps({"type": "result", "session_id": REAL_SESSION,
                               "provider": "framewharf", "model": "qwen4-max"})
# Real Q3 harness error envelope (rc=1, ~2.8s, no step/tool/text).
Q3_ERROR_ENVELOPE = json.dumps({"type": "error", "timestamp": 1796190270619, "sessionID": Q3_SESSION,
                                "error": {"name": "UnknownError",
                                          "data": {"message": "Unexpected server error. Check server logs for details.",
                                                   "ref": "err_0e318f18"}}})

# The 4 new 03/12 CMU cases (measured from route_measurements/council_events):
# all ope, framewharf/qwen4-max, RISK high / DEV high, rc=0, real work 22-50 min.
CASES_0312 = (
    ("run-0ae466bc-5376-4756-a81c-9ab97693886e", "ses_cmu_simulated_case1"),
    ("run-2b18fc33-89b2-4095-9fd0-7af7f8c1e7ba", "ses_cmu_simulated_case2"),
    ("run-5802d5ed-eace-4ae4-bf5a-0aa92d32ed7a", "ses_cmu_simulated_case3"),
    (REAL_REQUEST, REAL_SESSION),
)


def _resolution(provider="framewharf", model="framewharf/qwen4-max", status="unverified"):
    return srv.CouncilModelResolution(
        requested_provider=provider, requested_model=model,
        resolved_provider=provider, resolved_model=model, resolution_status=status)


def _broker_raw(session=REAL_SESSION, provider="framewharf", model="qwen4-max"):
    envelope = json.dumps({"type": "result", "session_id": session, "provider": provider, "model": model})
    return NL.join([REAL_STEP_START, envelope, REAL_STEP_FINISH, REAL_TEXT])


class TestCMUBindingAndCanonicalization(unittest.TestCase):
    """M1 + M5 at finalize level, plus the unchanged-gate positive controls."""

    def test_session_anchored_envelope_without_request_id_attests(self):
        # The plugin binds by session_id only; a set expected_request must not
        # discard an envelope that merely LACKS request_id (pre-fix: skipped).
        final, error = srv._council_finalize_model_resolution(
            _resolution(), _broker_raw(), risk_level="high", dev_level="high",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "")
        self.assertEqual(final.resolution_status, "exact")
        self.assertEqual(final.observed_provider, "framewharf")
        self.assertEqual(final.observed_model, "qwen4-max")

    def test_canonicalized_native_identity_becomes_exact(self):
        # observed bare modelID vs resolved provider-qualified catalog id.
        final, error = srv._council_finalize_model_resolution(
            _resolution(), _broker_raw(), risk_level="high",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "")
        self.assertEqual(final.resolution_status, "exact")

    def test_wrong_session_envelope_still_rejected(self):
        raw = _broker_raw(session="ses_foreign")
        final, error = srv._council_finalize_model_resolution(
            _resolution(), raw, risk_level="high",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "COUNCIL_MODEL_UNVERIFIED")
        self.assertEqual((final.observed_provider, final.observed_model), (None, None))

    def test_present_wrong_request_id_still_rejected(self):
        envelope = json.dumps({"type": "result", "session_id": REAL_SESSION, "request_id": "run-foreign",
                               "provider": "framewharf", "model": "qwen4-max"})
        final, error = srv._council_finalize_model_resolution(
            _resolution(), envelope, risk_level="high",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "COUNCIL_MODEL_UNVERIFIED")
        self.assertEqual((final.observed_provider, final.observed_model), (None, None))

    def test_no_binding_at_all_still_rejected(self):
        envelope = json.dumps({"type": "result", "provider": "framewharf", "model": "qwen4-max"})
        final, error = srv._council_finalize_model_resolution(
            _resolution(), envelope, risk_level="high",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "COUNCIL_MODEL_UNVERIFIED")

    def test_conflicting_identities_still_rejected(self):
        raw = NL.join([
            json.dumps({"type": "result", "session_id": REAL_SESSION, "provider": "framewharf", "model": "qwen4-max"}),
            json.dumps({"type": "result", "session_id": REAL_SESSION, "provider": "other", "model": "qwen4-max"}),
        ])
        final, error = srv._council_finalize_model_resolution(
            _resolution(), raw, risk_level="high", request_id=REAL_REQUEST, session_id=REAL_SESSION)
        self.assertEqual((error, final.resolution_status), ("COUNCIL_MODEL_ATTESTATION_CONFLICT", "unavailable"))

    def test_model_substitution_still_rejected(self):
        final, error = srv._council_finalize_model_resolution(
            _resolution(), _broker_raw(model="some-other-model"), risk_level="high",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "COUNCIL_MODEL_SUBSTITUTED")
        self.assertEqual(final.resolution_status, "unavailable")

    def test_provider_substitution_still_rejected(self):
        final, error = srv._council_finalize_model_resolution(
            _resolution(), _broker_raw(provider="impostor"), risk_level="high",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "COUNCIL_MODEL_SUBSTITUTED")

    def test_qualified_observed_model_with_foreign_prefix_rejected(self):
        # bare-id canonicalization must not let 'other/qwen4-max' pass as framewharf.
        final, error = srv._council_finalize_model_resolution(
            _resolution(), _broker_raw(provider="", model="other/qwen4-max"), risk_level="high",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "COUNCIL_MODEL_SUBSTITUTED")

    def test_explicit_fallback_does_not_become_exact(self):
        final, error = srv._council_finalize_model_resolution(
            _resolution(status="explicit_fallback"), _broker_raw(), risk_level="low",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "")
        self.assertEqual(final.resolution_status, "explicit_fallback")

    def test_low_risk_unverified_still_passes(self):
        # Regression guard for the 26/11 low-risk completed cases: no identity,
        # low risk -> no error (the gate was, and stays, high-risk-only).
        final, error = srv._council_finalize_model_resolution(
            _resolution(), NL.join([REAL_STEP_START, REAL_TEXT]),
            risk_level="unknown", dev_level="unknown", request_id=REAL_REQUEST,
            session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "")
        self.assertEqual(final.resolution_status, "unverified")

    def test_four_0312_high_high_cases_become_exact(self):
        for request_id, session in CASES_0312:
            raw = NL.join([
                json.dumps({"type": "step_start", "sessionID": session, "part": {"sessionID": session, "type": "step-start"}}),
                json.dumps({"type": "result", "session_id": session, "provider": "framewharf", "model": "qwen4-max"}),
                json.dumps({"type": "text", "sessionID": session, "part": {"type": "text", "text": "DONE case"}}),
            ])
            final, error = srv._council_finalize_model_resolution(
                _resolution(), raw, risk_level="high", dev_level="high",
                request_id=request_id, session_id=session, returncode=0)
            self.assertEqual(error, "", request_id)
            self.assertEqual(final.resolution_status, "exact", request_id)
            self.assertEqual(final.observed_model, "qwen4-max", request_id)
            self.assertEqual(final.observed_provider, "framewharf", request_id)


class TestCMUHarnessErrorLabels(unittest.TestCase):
    """M3 at finalize level: the real harness cause is never masked by CMU."""

    def test_native_error_envelope_keeps_real_label(self):
        final, error = srv._council_finalize_model_resolution(
            _resolution(provider="xingchi3", model="xingchi3/xingchi-pool"),
            Q3_ERROR_ENVELOPE, risk_level="high", dev_level="high",
            request_id="run-19d0bd0b-334a-4cb1-8718-4b065dea893b", session_id=Q3_SESSION, returncode=1)
        self.assertEqual(error, "COUNCIL_HARNESS_ERROR:UnknownError:err_0e318f18")
        self.assertNotEqual(error, "COUNCIL_MODEL_UNVERIFIED")
        self.assertEqual(final.resolution_status, "unavailable")

    def test_rc_nonzero_without_envelope_keeps_exit_label(self):
        final, error = srv._council_finalize_model_resolution(
            _resolution(), "plain crash text", risk_level="high", dev_level="high",
            request_id=REAL_REQUEST, session_id="", returncode=2)
        self.assertEqual(error, "COUNCIL_HARNESS_ERROR:exit_2")

    def test_rc0_clean_run_unaffected(self):
        final, error = srv._council_finalize_model_resolution(
            _resolution(), _broker_raw(), risk_level="high",
            request_id=REAL_REQUEST, session_id=REAL_SESSION, returncode=0)
        self.assertEqual(error, "")
        self.assertEqual(final.resolution_status, "exact")

    def test_argv_too_long_still_named(self):
        phrase = "command line " + "is too " + "long"
        final, error = srv._council_finalize_model_resolution(
            _resolution(), "The " + phrase + ".", risk_level="high", returncode=1)
        self.assertEqual(error, "COUNCIL_HARNESS_ARGV_TOO_LONG")


class _FakeProc:
    def __init__(self, returncode=0):
        self.pid = 424242
        self.returncode = returncode
        self.stdout = None
        self.stderr = None

    def wait(self, timeout=None):
        return self.returncode


class TestCMUBrokerRunner(unittest.TestCase):
    """M1+M2+M3 end-to-end through _council_run_agent in broker mode (mocked spawn)."""

    def _run(self, stdout_text, returncode=0, timed_out=False, events=None,
             request_id=REAL_REQUEST, resolution=None):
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
                mock.patch.object(srv, "_council_agent_command", return_value=["opencode.exe", "run", "--format", "json", "prompt"]),
                mock.patch.object(srv.subprocess, "Popen", return_value=proc),
                mock.patch.object(srv, "_council_communicate_idle", return_value=(stdout_text, "", timed_out, "idle" if timed_out else "")),
                mock.patch.object(srv, "_council_runtime_set_worker_pid", return_value=None),
                mock.patch.object(srv, "_council_kill_process_tree", return_value=None),
                mock.patch.object(srv, "_council_cleanup_broker_session_async", side_effect=spy_cleanup),
                mock.patch.object(srv, "_council_finalize_model_resolution", side_effect=spy_finalize),
            ):
                result = srv._council_run_agent(
                    "ope", "prompt", 600, "broker", "", request_id, "ope::framewharf/qwen4-max",
                    "framewharf", "framewharf/qwen4-max", resolution.as_dict(), "high", "high")
        return result, events

    def test_broker_finalizes_before_cleanup_with_real_session(self):
        result, events = self._run(_broker_raw())
        order = [name for name, _ in events]
        self.assertEqual(order, ["finalize", "cleanup"])
        self.assertEqual(events[0][1], REAL_SESSION)

    def test_broker_acceptance_exact_ok_reply(self):
        result, _ = self._run(_broker_raw())
        self.assertEqual(result.get("returncode"), 0)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual(result.get("error_name"), "")
        resolution = result.get("model_resolution") or {}
        self.assertEqual(resolution.get("resolution_status"), "exact")
        self.assertEqual(resolution.get("observed_provider"), "framewharf")
        self.assertEqual(resolution.get("observed_model"), "qwen4-max")
        self.assertIn("DONE", result.get("reply", ""))
        self.assertEqual(result.get("session_id"), REAL_SESSION)

    def test_broker_rc1_native_error_not_cmu(self):
        result, _ = self._run(Q3_ERROR_ENVELOPE, returncode=1,
                              request_id="run-19d0bd0b-334a-4cb1-8718-4b065dea893b",
                              resolution=_resolution(provider="xingchi3", model="xingchi3/xingchi-pool"))
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_HARNESS_ERROR:UnknownError:err_0e318f18")
        self.assertNotEqual(result.get("error_name"), "COUNCIL_MODEL_UNVERIFIED")

    def test_timeout_partial_error_keeps_harness_label_and_timeout_cause(self):
        result, _ = self._run(Q3_ERROR_ENVELOPE, returncode=0, timed_out=True)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error"), "timeout")
        self.assertTrue(str(result.get("error_name", "")).startswith("COUNCIL_HARNESS_ERROR"),
                        result.get("error_name"))

    def test_broker_mismatched_identity_still_rejected_end_to_end(self):
        result, _ = self._run(_broker_raw(model="impostor-model"))
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_SUBSTITUTED")
        self.assertEqual(result.get("reply"), "")


class TestCMUCapabilityCheck(unittest.TestCase):
    """M4: admission blocks only high-risk routes WITHOUT an available attest adapter."""

    HIGH_TEXT = "RISK_LEVEL: high" + NL + "DEV_LEVEL: high" + NL + "Do the bounded fix."
    LOW_TEXT = "RISK_LEVEL: low" + NL + "DEV_LEVEL: low" + NL + "Do the bounded fix."

    def test_capability_sot_declaration_exists(self):
        self.assertTrue(hasattr(srv, "_council_attest_capability"))
        self.assertEqual(srv._COUNCIL_ATTEST_EMITTER_FORMATS, ("opencode-plugin",))
        spec = srv.ct._MA_HOOK_ADAPTER.get("opencode-plugin")
        self.assertEqual(spec, ("opencode-gates.js", "toola-gates.js"))

    def test_ope_capable_clau_not_on_live_registry(self):
        self.assertTrue(hasattr(srv, "_council_attest_capability"))
        ope = srv._council_attest_capability("ope")
        clau = srv._council_attest_capability("clau")
        self.assertTrue(ope.get("capable"), ope)
        self.assertFalse(clau.get("capable"), clau)
        self.assertEqual(clau.get("reason"), "no_attest_emitter_format")

    def test_capability_reads_registry_and_installed_file(self):
        self.assertTrue(hasattr(srv, "_council_attest_capability"))
        with tempfile.TemporaryDirectory() as tmp:
            hooks = Path(tmp)
            reg = {"agents": {"opencode": {"route_id": "ope", "hook_format": "opencode-plugin", "hooks_dir": str(hooks)}}}
            with mock.patch.object(srv.ct, "_load_agents_registry", return_value=reg):
                missing = srv._council_attest_capability("ope")
                self.assertFalse(missing.get("capable"))
                self.assertEqual(missing.get("reason"), "adapter_not_installed")
                (hooks / "toola-gates.js").write_text("// installed adapter", encoding="utf-8")
                present = srv._council_attest_capability("ope")
                self.assertTrue(present.get("capable"))
                self.assertEqual(present.get("adapter_path"), str(hooks / "toola-gates.js"))

    def _preack(self, target, text, provider, model):
        with (
            mock.patch.object(srv, "_council_valid_models", return_value=None),
            mock.patch.object(srv, "_council_requested_model", return_value=(provider, model)),
        ):
            return srv._council_preack_resolution_error(target, text, provider, model)

    def test_preack_blocks_high_risk_route_without_adapter(self):
        blocked = self._preack("clau", self.HIGH_TEXT, "claude", "claude-opus-5")
        self.assertIsNotNone(blocked)
        self.assertEqual(blocked.get("error_name"), "COUNCIL_MODEL_ATTEST_UNSUPPORTED")
        self.assertFalse((blocked.get("attest_capability") or {}).get("capable"))

    def test_preack_admits_attest_capable_high_risk_route(self):
        # ope has the installed opencode-plugin adapter on this machine (measured).
        admitted = self._preack("ope", self.HIGH_TEXT, "framewharf", "framewharf/qwen4-max")
        self.assertIsNone(admitted)

    def test_preack_admits_low_risk_any_route(self):
        self.assertIsNone(self._preack("clau", self.LOW_TEXT, "claude", "claude-opus-5"))
        self.assertIsNone(self._preack("ope", self.LOW_TEXT, "framewharf", "framewharf/qwen4-max"))

    def test_preack_unavailable_still_wins_first(self):
        with (
            mock.patch.object(srv, "_council_valid_models", return_value=["other"]),
            mock.patch.object(srv, "_council_requested_model", return_value=("claude", "missing-model")),
        ):
            blocked = srv._council_preack_resolution_error("clau", self.HIGH_TEXT, "claude", "missing-model")
        self.assertIsNotNone(blocked)
        self.assertEqual(blocked.get("error_name"), "COUNCIL_MODEL_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()