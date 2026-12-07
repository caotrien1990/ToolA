"""CMU round-7 fixer tests (audit r6 MEDIUM-1: evidence lost by pick-one).

r6 chose ONE "fullest" identity as observed; complementary partials
(model-only "other" + provider-only of the right provider) lost the
wrong-model evidence and low risk accepted the reply. r7 PRESERVES every
observed provider/model field: substitution is checked PER FIELD over the
WHOLE identity set, the pairwise conflict keeps the r6 mechanism, and
complementary partials never upgrade to exact. Each mechanism test is RED
by behavioral ASSERTION on post-r6, GREEN after r7.
"""
import itertools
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


class TestR7EvidencePreservation(unittest.TestCase):
    """MEDIUM-1: every observed field survives into the substitution check."""

    def _complementary_raw(self, route, reverse=False):
        provider, _requested, bare, qualified = route
        wrong_model = _envelope(model="other")
        right_provider = _envelope(provider=provider)
        pair = [right_provider, wrong_model] if reverse else [wrong_model, right_provider]
        return NL.join([_step()] + pair + [_text()])

    def test_complementary_partials_low_risk_rejected_substituted(self):
        # Auditor genuine repro: model "other" + provider-only of the route,
        # low/low. post-r6 accepted ok:true/unverified; r7 must REJECT with
        # the mismatch label and keep the wrong-model evidence.
        # R8 LOW-1: each invocation runs its OWN requested route (spy proves
        # all three routes are really dispatched, not the framewharf default).
        seen_routes = []
        real_run = srv._council_run_agent

        def spy_run(*a, **k):
            seen_routes.append((k.get("provider_override") or (a[7] if len(a) > 7 else ""),
                                k.get("model_override") or (a[8] if len(a) > 8 else "")))
            return real_run(*a, **k)

        with mock.patch.object(srv, "_council_run_agent", side_effect=spy_run):
            for route in ROUTES:
                for reverse in (False, True):
                    raw = self._complementary_raw(route, reverse)
                    result = _run_broker(raw, resolution=_resolution(route[0], route[1]))
                    self.assertFalse(result.get("ok"), (route[0], reverse, result.get("error")))
                    self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_SUBSTITUTED",
                                     (route[0], reverse))
                    self.assertEqual(result.get("reply"), "", (route[0], reverse))
                    mr = result.get("model_resolution") or {}
                    self.assertEqual(mr.get("resolution_status"), "unavailable")
                    self.assertEqual(mr.get("observed_model"), "other", (route[0], reverse))
                    self.assertEqual(mr.get("observed_provider"), route[0], (route[0], reverse))
                    self.assertEqual(mr.get("requested_provider"), route[0], (route[0], reverse))
                    self.assertEqual(mr.get("requested_model"), route[1], (route[0], reverse))
        self.assertEqual(len(seen_routes), 6)
        self.assertEqual({p for p, _m in seen_routes},
                         {"framewharf", "nvidia", "openrouter"})

    def test_complementary_partials_high_risk_keeps_mismatch_label(self):
        for route in ROUTES:
            raw = self._complementary_raw(route)
            final, error = _finalize(raw, _resolution(route[0], route[1]),
                                     risk="high", dev="high")
            self.assertEqual(error, "COUNCIL_MODEL_SUBSTITUTED", route[0])
            self.assertNotEqual(error, "COUNCIL_MODEL_UNVERIFIED", route[0])
            self.assertEqual(final.resolution_status, "unavailable")
            self.assertEqual(final.observed_model, "other", route[0])

    def test_wrong_provider_partial_plus_full_correct_model_substituted(self):
        # provider-only "other" beside a FULL correct envelope: pairwise
        # conflict (r6 mechanism) keeps CONFLICT; the provider evidence is
        # not discarded by pick-one.
        raw = NL.join([_step(), _envelope(provider="framewharf", model="qwen4-max"),
                       _envelope(provider="other"), _text()])
        result = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_ATTESTATION_CONFLICT")
        self.assertEqual(result.get("reply"), "")

    def test_two_different_wrong_model_partials_conflict_keeps_r6(self):
        # Two partials disagreeing on the model field BOTH carry: pairwise
        # conflict (r6 mechanism, matrix rows 20/48/76 audited) stays
        # CONFLICT; the evidence set is still returned whole.
        raw = NL.join([_step(), _envelope(model="other"), _envelope(model="other2"), _text()])
        final, error = _finalize(raw)
        self.assertEqual(error, "COUNCIL_MODEL_ATTESTATION_CONFLICT")
        self.assertEqual(final.resolution_status, "unavailable")
        self.assertEqual(final.observed_model, None)

    def test_wrong_model_plus_correct_provider_partial_substituted(self):
        # The auditor regression cell: model-only WRONG + provider-only
        # CORRECT do not disagree on any shared field -> no pairwise
        # conflict, but the wrong-model evidence must survive (r6 lost it).
        raw = NL.join([_step(), _envelope(model="other"),
                       _envelope(provider="framewharf"), _text()])
        final, error = _finalize(raw)
        self.assertEqual(error, "COUNCIL_MODEL_SUBSTITUTED")
        self.assertEqual(final.resolution_status, "unavailable")
        self.assertEqual(final.observed_model, "other")
        self.assertEqual(final.observed_provider, "framewharf")

    def test_attest_preserves_both_partial_fields(self):
        # Behavioral pin, no API-shape dependency: BOTH partial fields survive
        # into the decision -- the wrong model is reported AND the provider
        # evidence is kept (r6 pick-one reported provider only, model None).
        raw = NL.join([_step(), _envelope(model="other"),
                       _envelope(provider="framewharf"), _text()])
        result = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_SUBSTITUTED")
        mr = result.get("model_resolution") or {}
        self.assertEqual(mr.get("observed_model"), "other")
        self.assertEqual(mr.get("observed_provider"), "framewharf")
        self.assertEqual(result.get("reply"), "")


class TestR7Controls(unittest.TestCase):
    """r6-audited behavior that must NOT change."""

    def test_agreeing_provider_partial_still_exact(self):
        raw = NL.join([_step(), _envelope(provider="framewharf", model="qwen4-max"),
                       _envelope(provider="framewharf"), _text()])
        result = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")

    def test_agreeing_model_partial_still_exact(self):
        raw = NL.join([_step(), _envelope(provider="framewharf", model="qwen4-max"),
                       _envelope(model="qwen4-max"), _text()])
        result = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")

    def test_single_model_only_other_still_substituted(self):
        raw = NL.join([_step(), _envelope(model="other"), _text()])
        result = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_SUBSTITUTED")
        self.assertEqual(result.get("reply"), "")
        self.assertEqual((result.get("model_resolution") or {}).get("observed_model"), "other")

    def test_full_vs_full_conflict_still_conflict(self):
        raw = NL.join([_step(), _envelope(provider="framewharf", model="qwen4-max"),
                       _envelope(provider="other", model="other"), _text()])
        result = _run_broker(raw)
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_name"), "COUNCIL_MODEL_ATTESTATION_CONFLICT")
        self.assertEqual(result.get("reply"), "")

    def test_identityless_envelope_control_still_exact(self):
        raw = NL.join([_step(), _envelope(provider="framewharf", model="qwen4-max"),
                       _envelope(), _text()])
        result = _run_broker(raw)
        self.assertTrue(result.get("ok"), result.get("error"))
        self.assertEqual((result.get("model_resolution") or {}).get("resolution_status"), "exact")

    def test_complementary_agreeing_partials_never_exact(self):
        # provider-only + model-only of the RIGHT route: no mismatch, but no
        # FULL envelope either -> unverified (r6 rule preserved), low risk
        # completes, high risk rejects CMU. Never exact.
        raw = NL.join([_step(), _envelope(provider="framewharf"),
                       _envelope(model="qwen4-max"), _text()])
        low = _run_broker(raw, risk="low", dev="low")
        self.assertTrue(low.get("ok"), low.get("error"))
        self.assertEqual((low.get("model_resolution") or {}).get("resolution_status"), "unverified")
        high = _run_broker(raw, risk="high", dev="high")
        self.assertFalse(high.get("ok"))
        self.assertEqual(high.get("error_name"), "COUNCIL_MODEL_UNVERIFIED")


class TestR7CombinationMatrix(unittest.TestCase):
    """363-combination style regression: every ordered pair of identity
    envelopes over {absent, correct, wrong} x {provider, model} per route,
    both orders, low and high risk. Pins the post-r7 verdict for each cell;
    the pre/post-r6 comparison is measured separately in the evidence run."""

    def _cells(self, route):
        provider, requested, bare, qualified = route
        options = [(None, None), (provider, bare), (provider, qualified),
                   (provider, None), (None, bare), (None, qualified),
                   (None, "other"), ("other", None)]
        for a, b in itertools.product(options, repeat=2):
            yield a, b

    def _verdict(self, route, a, b, risk):
        envelopes = []
        for p, m in (a, b):
            if p is None and m is None:
                envelopes.append(_envelope())
            else:
                envelopes.append(_envelope(provider=p, model=m))
        raw = NL.join([_step()] + envelopes + [_text()])
        final, error = _finalize(raw, _resolution(route[0], route[1]),
                                 risk=risk, dev=risk)
        return error, final.resolution_status

    def test_matrix_no_false_exact_and_mismatch_never_masked(self):
        for route in ROUTES:
            provider, requested, bare, qualified = route
            for a, b in self._cells(route):
                for risk in ("low", "high"):
                    error, status = self._verdict(route, a, b, risk)
                    cell = (route[0], a, b, risk)
                    if status == "exact":
                        # exact only with a FULL correct envelope present
                        fulls = [(p, m) for p, m in (a, b) if p and m]
                        self.assertTrue(fulls, cell)
                        self.assertTrue(any(
                            p == provider and srv._council_canonical_model_id(m, provider) == bare
                            for p, m in fulls), cell)
                    wrong_model = any(m is not None and m not in (bare, qualified)
                                      for _p, m in (a, b))
                    wrong_provider = any(p is not None and p != provider
                                         for p, _m in (a, b))
                    if wrong_model or wrong_provider:
                        self.assertIn(error, ("COUNCIL_MODEL_SUBSTITUTED",
                                              "COUNCIL_MODEL_ATTESTATION_CONFLICT"), cell)
                        self.assertEqual(status, "unavailable", cell)
                        self.assertNotEqual(error, "", cell)
                        self.assertNotEqual(error, "COUNCIL_MODEL_UNVERIFIED", cell)


if __name__ == "__main__":
    unittest.main()