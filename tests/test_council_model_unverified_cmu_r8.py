"""CMU round-8 fixer tests (audit r7 MEDIUM-1 + LOW-1).

MEDIUM-1: the conflict gate canonicalized model ids with a hint inferred from
provider fields INSIDE the evidence; two model-only partials that are the
bare/qualified forms of ONE resolved route model ("qwen4-max" vs
"framewharf/qwen4-max") were rejected as CONFLICT. r8 passes the RESOLVED
route provider into _council_attest_model -> _council_identity_conflict, one
canonicalization source shared with the substitution check and the watch.
Invariants kept: complementary partials never form an exact identity
(has_full_identity, r6/r7); genuine conflict/substitution still rejects.
Each mechanism test is RED by behavioral ASSERTION on post-r7, GREEN after r8.
LOW-1 (r7 test route coverage) is fixed in the r7 file itself.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import orchestrator_server as srv

NL = chr(10)
REAL_REQUEST = "run-064cb93a-ea8e-4364-9b2a-ec7c7fbdd500"
SESSION = "ses-a"

ROUTES = (
    ("framewharf", "framewharf/qwen4-max", "qwen4-max", "framewharf/qwen4-max"),
    ("nvidia", "nvidia/minimaxai/minimax-m3.1-flash",
     "minimaxai/minimax-m3.1-flash", "nvidia/minimaxai/minimax-m3.1-flash"),
    ("openrouter", "openrouter/minimax/minimax-m3.1-flash",
     "minimax/minimax-m3.1-flash", "openrouter/minimax/minimax-m3.1-flash"),
)


def _resolution(provider="framewharf", model="framewharf/qwen4-max", status="unverified"):
    return srv.CouncilModelResolution(
        requested_provider=provider, requested_model=model,
        resolved_provider=provider, resolved_model=model, resolution_status=status)


def _step(session=SESSION):
    return json.dumps({"type": "step_start", "sessionID": session,
                       "part": {"sessionID": session, "type": "step-start"}})


def _text(session=SESSION, text="DONE ses-a"):
    return json.dumps({"type": "text", "sessionID": session,
                       "part": {"sessionID": session, "type": "text", "text": text}})


def _envelope(provider=None, model=None, session=SESSION, request_id=None):
    obj = {"type": "result", "session_id": session}
    if provider is not None:
        obj["provider"] = provider
    if model is not None:
        obj["model"] = model
    if request_id is not None:
        obj["request_id"] = request_id
    return json.dumps(obj)


def _finalize(raw, resolution=None, risk="low", dev="low"):
    return srv._council_finalize_model_resolution(
        resolution or _resolution(), raw, risk_level=risk, dev_level=dev,
        request_id=REAL_REQUEST, session_id=SESSION, returncode=0)


class _FakeProc:
    def __init__(self, returncode=0):
        self.pid = 424242
        self.returncode = returncode
        self.stdout = None
        self.stderr = None

    def wait(self, timeout=None):
        return self.returncode


def _run_broker(stdout_text, resolution=None, risk="low", dev="low"):
    resolution = resolution or _resolution()
    proc = _FakeProc()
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
                "ope", "prompt", 600, "broker", "", REAL_REQUEST,
                "ope::" + resolution.resolved_model,
                resolution.resolved_provider, resolution.resolved_model,
                resolution.as_dict(), risk, dev)
    return result


def _equivalent_pair_raw(route, reverse=False, with_provider=False):
    provider, _requested, bare, qualified = route
    pair = [_envelope(model=bare), _envelope(model=qualified)]
    if reverse:
        pair = pair[::-1]
    if with_provider:
        pair = pair + [_envelope(provider=provider)]
    return NL.join([_step()] + pair + [_text()])


class TestR8RouteHintCanonicalization(unittest.TestCase):
    """MEDIUM-1: equivalent model-only partials must not be a conflict."""

    def test_equivalent_model_pair_low_risk_unverified_all_routes(self):
        # Auditor repro: 3 providers x 2 orders, child-level broker run with
        # the route's OWN resolution. post-r7: CONFLICT/unavailable/reply "".
        seen_routes = []
        real_run = srv._council_run_agent

        def spy_run(*a, **k):
            seen_routes.append((a[7] if len(a) > 7 else k.get("provider_override", ""),
                                a[8] if len(a) > 8 else k.get("model_override", "")))
            return real_run(*a, **k)

        with mock.patch.object(srv, "_council_run_agent", side_effect=spy_run):
            for route in ROUTES:
                for reverse in (False, True):
                    raw = _equivalent_pair_raw(route, reverse)
                    result = _run_broker(raw, resolution=_resolution(route[0], route[1]))
                    cell = (route[0], reverse)
                    self.assertTrue(result.get("ok"), (cell, result.get("error")))
                    self.assertEqual(result.get("error_name"), "", cell)
                    mr = result.get("model_resolution") or {}
                    self.assertEqual(mr.get("resolution_status"), "unverified", cell)
                    self.assertEqual(mr.get("requested_provider"), route[0], cell)
                    self.assertEqual(mr.get("requested_model"), route[1], cell)
                    self.assertEqual(result.get("reply"), "DONE ses-a", cell)
        self.assertEqual(len(seen_routes), 6)
        self.assertEqual({p for p, _m in seen_routes},
                         {"framewharf", "nvidia", "openrouter"})

    def test_equivalent_pair_plus_provider_partial_still_unverified(self):
        for route in ROUTES:
            raw = _equivalent_pair_raw(route, with_provider=True)
            result = _run_broker(raw, resolution=_resolution(route[0], route[1]))
            self.assertTrue(result.get("ok"), (route[0], result.get("error")))
            mr = result.get("model_resolution") or {}
            self.assertEqual(mr.get("resolution_status"), "unverified", route[0])
            self.assertNotEqual(mr.get("resolution_status"), "exact", route[0])

    def test_equivalent_pair_high_risk_keeps_current_label(self):
        # Declared high-risk behavior: no FULL identity envelope -> cannot
        # attest exact -> COUNCIL_MODEL_UNVERIFIED (not CONFLICT, not exact).
        for route in ROUTES:
            raw = _equivalent_pair_raw(route)
            final, error = _finalize(raw, _resolution(route[0], route[1]),
                                     risk="high", dev="high")
            self.assertEqual(error, "COUNCIL_MODEL_UNVERIFIED", route[0])
            self.assertEqual(final.resolution_status, "unverified", route[0])

    def test_conflict_helper_route_hint_equivalence(self):
        # One canonicalization source: with the resolved route hint the two
        # forms are equivalent; without any hint they differ (fallback kept).
        ids = {("", "qwen4-max"), ("", "framewharf/qwen4-max")}
        self.assertFalse(srv._council_identity_conflict(ids, "framewharf"))
        self.assertTrue(srv._council_identity_conflict(ids))
        nvidia_ids = {("", "minimaxai/minimax-m3.1-flash"),
                      ("", "nvidia/minimaxai/minimax-m3.1-flash")}
        self.assertFalse(srv._council_identity_conflict(nvidia_ids, "nvidia"))

    def test_evidence_own_provider_beats_route_hint(self):
        # A provider-qualified model from ANOTHER provider must not be
        # stripped by the route hint: with hint framewharf the nvidia-qualified
        # form keeps its prefix while the bare form does not -> genuine
        # disagreement. The envelope's OWN provider field also wins over the
        # route hint for its own canonicalization.
        ids = {("", "nvidia/minimaxai/minimax-m3.1-flash"),
               ("", "minimaxai/minimax-m3.1-flash")}
        self.assertTrue(srv._council_identity_conflict(ids, "framewharf"))
        self.assertFalse(srv._council_identity_conflict(ids, "nvidia"))
        own = {("nvidia", "nvidia/minimaxai/minimax-m3.1-flash"),
               ("", "minimaxai/minimax-m3.1-flash")}
        self.assertFalse(srv._council_identity_conflict(own, "framewharf"))


class TestR8GenuineRejectControls(unittest.TestCase):
    """Real conflict/substitution must still reject after the hint fix."""

    def test_genuinely_different_model_pair_still_conflict(self):
        for route in ROUTES:
            raw = NL.join([_step(), _envelope(model=route[2]),
                           _envelope(model="other"), _text()])
            final, error = _finalize(raw, _resolution(route[0], route[1]))
            self.assertEqual(error, "COUNCIL_MODEL_ATTESTATION_CONFLICT", route[0])
            self.assertEqual(final.resolution_status, "unavailable", route[0])

    def test_single_wrong_model_only_still_substituted(self):
        for route in ROUTES:
            raw = NL.join([_step(), _envelope(model="other"), _text()])
            result = _run_broker(raw, resolution=_resolution(route[0], route[1]))
            self.assertFalse(result.get("ok"), route[0])
            self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_SUBSTITUTED", route[0])
            self.assertEqual(result.get("reply"), "", route[0])

    def test_wrong_model_plus_provider_partial_still_substituted(self):
        for route in ROUTES:
            raw = NL.join([_step(), _envelope(model="other"),
                           _envelope(provider=route[0]), _text()])
            final, error = _finalize(raw, _resolution(route[0], route[1]))
            self.assertEqual(error, "COUNCIL_MODEL_SUBSTITUTED", route[0])
            self.assertEqual(final.observed_model, "other", route[0])

    def test_full_vs_full_conflict_unchanged(self):
        raw = NL.join([_step(), _envelope(provider="framewharf", model="qwen4-max"),
                       _envelope(provider="other", model="other"), _text()])
        result = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_ATTESTATION_CONFLICT")
        self.assertEqual(result.get("reply"), "")

    def test_wrong_provider_partial_plus_full_still_conflict(self):
        raw = NL.join([_step(), _envelope(provider="framewharf", model="qwen4-max"),
                       _envelope(provider="other"), _text()])
        final, error = _finalize(raw)
        self.assertEqual(error, "COUNCIL_MODEL_ATTESTATION_CONFLICT")

    def test_full_correct_identity_still_exact(self):
        raw = NL.join([_step(), _envelope(provider="framewharf", model="qwen4-max"),
                       _text()])
        result = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")


if __name__ == "__main__":
    unittest.main()