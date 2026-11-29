"""TQF: the 60s wait-timeout path must name the wait and the holder.

Measured defect: both admission rejections (immediate queue-full and
wait-timeout) raised the SAME "is full" message, so a TOOL_QUEUE_FULL audit
row could not distinguish a full queue from a wedged holder, and the compact
whitelist dropped the admission dict entirely. The timeout path now says
"timed out after <N>s waiting for the <category> slot (waiters/capacity);
holder=<op> held_for=<sec>s" when a holder exists; the queue-full path keeps
its "is full" message. PINNED: error_name TOOL_QUEUE_FULL on both, retryable
/ retry_after_seconds / ca_next_action unchanged, as_payload carries the FULL
admission status, and the semaphore/queue mechanics are untouched.
"""
import asyncio
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import orchestrator_server as srv  # noqa: E402


class TqfMessagePaths(unittest.TestCase):
    STATUS = {
        "category": "test", "limit": 2, "held": 2, "waiters": 6,
        "queue_capacity": 6, "queue_rejected": 1,
        "holder_op_id": "op-holder-1", "held_for_sec": 61.5,
        "oldest_wait_ms": 60000.0,
    }

    def test_timeout_path_names_timed_out_and_holder(self):
        exc = srv.ToolAdmissionOverloaded("test", dict(self.STATUS), timed_out=True)
        msg = str(exc)
        assert "timed out after" in msg
        assert "waiting for the test slot (6/6)" in msg
        assert "holder=op-holder-1" in msg
        assert "held_for=61.5s" in msg
        assert "is full" not in msg

    def test_timeout_path_without_holder_omits_holder_clause(self):
        status = dict(self.STATUS, holder_op_id=None, held_for_sec=None)
        msg = str(srv.ToolAdmissionOverloaded("test", status, timed_out=True))
        assert "timed out after" in msg
        assert "holder=" not in msg

    def test_queue_full_path_keeps_is_full_message(self):
        exc = srv.ToolAdmissionOverloaded("test", dict(self.STATUS))
        msg = str(exc)
        assert msg == "tool admission queue 'test' is full (6/6)"
        assert "timed out" not in msg

    def test_error_name_and_retry_contract_pinned_on_both_paths(self):
        for timed_out in (False, True):
            payload = srv.ToolAdmissionOverloaded(
                "test", dict(self.STATUS), timed_out=timed_out).as_payload()
            assert payload["error_name"] == "TOOL_QUEUE_FULL"
            assert payload["retryable"] is True
            assert payload["retry_after_seconds"] == 1
            assert payload["ca_next_action"] == "retry_after_tool_queue_capacity_frees"
            assert payload["admission"] == self.STATUS  # FULL status, not bounded


class TqfCompactKeepsAdmission(unittest.TestCase):
    FULL = dict(TqfMessagePaths.STATUS)

    def test_compact_keeps_bounded_admission(self):
        compact = srv._compact_accounting_result(
            {"ok": False, "error_name": "TOOL_QUEUE_FULL",
             "admission": dict(self.FULL)}, {})
        adm = compact["admission"]
        assert adm == {
            "category": "test", "holder_op_id": "op-holder-1",
            "limit": 2, "held": 2, "waiters": 6, "queue_capacity": 6,
            "held_for_sec": 61.5, "oldest_wait_ms": 60000.0,
        }
        assert "queue_rejected" not in adm  # bounded whitelist only

    def test_compact_caps_long_strings_and_drops_non_dict(self):
        compact = srv._compact_accounting_result(
            {"ok": False, "admission": {"category": "c" * 500,
                                        "holder_op_id": "h" * 500}}, {})
        assert len(compact["admission"]["category"]) == 120
        assert len(compact["admission"]["holder_op_id"]) == 120
        assert "admission" not in srv._compact_accounting_result(
            {"ok": False, "admission": "not-a-dict"}, {})
        assert "admission" not in srv._compact_accounting_result({"ok": True}, {})

    def test_compact_drops_non_scalar_admission_values(self):
        """F1: dict/list values must be DROPPED, long strings capped at 120."""
        hostile = {
            "category": "test", "holder_op_id": "op-1",
            "limit": {"nested": "x" * 20000},
            "held": ["y" * 20000],
            "held_for_sec": ["z" * 20000],
            "waiters": "w" * 20000,
            "oldest_wait_ms": "v" * 20000,
            "queue_capacity": 6,
        }
        compact = srv._compact_accounting_result(
            {"ok": False, "admission": hostile}, {})
        adm = compact["admission"]
        assert "limit" not in adm
        assert "held" not in adm
        assert "held_for_sec" not in adm
        assert adm["waiters"] == "w" * 120
        assert adm["oldest_wait_ms"] == "v" * 120
        assert adm["queue_capacity"] == 6
        import json as _json
        assert len(_json.dumps(compact)) < 1000  # total stays bounded

    def test_compact_ok_true_with_admission_adds_nothing(self):
        """F2: admission is error-path only; ok=True must not keep it."""
        compact = srv._compact_accounting_result(
            {"ok": True, "admission": dict(self.FULL)}, {})
        assert "admission" not in compact


class TqfRealAcquirePaths(unittest.IsolatedAsyncioTestCase):
    """Drive _acquire_tool_semaphore itself; mechanics must stay unchanged."""

    CATEGORY = "test"

    async def asyncSetUp(self):
        for registry in (srv._TOOL_SEMS, srv._SEMAPHORE_HOLDERS,
                         srv._SEMAPHORE_WAITERS, srv._SEMAPHORE_WAITER_STARTED,
                         srv._SEMAPHORE_REJECTED):
            registry.pop(self.CATEGORY, None)

    async def asyncTearDown(self):
        sem = srv._TOOL_SEMS.pop(self.CATEGORY, None)
        if sem is not None:
            while srv._SEMAPHORE_HOLDERS.get(self.CATEGORY):
                op = next(iter(srv._SEMAPHORE_HOLDERS[self.CATEGORY]))
                srv._release_tool_semaphore(sem, self.CATEGORY, op)
        for registry in (srv._SEMAPHORE_HOLDERS, srv._SEMAPHORE_WAITERS,
                         srv._SEMAPHORE_WAITER_STARTED, srv._SEMAPHORE_REJECTED):
            registry.pop(self.CATEGORY, None)

    async def _wait_until(self, predicate, timeout=2.0):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not predicate():
            if loop.time() >= deadline:
                self.fail("condition was not reached before timeout")
            await asyncio.sleep(0.005)

    async def test_wait_timeout_raise_names_timed_out_and_holder(self):
        body = {}
        env = {"ORCH_SEM_TEST": "1", "ORCH_QUEUE_TEST": "4",
               "ORCH_SEM_WAIT_TIMEOUT_S": "1"}
        with mock.patch.dict(os.environ, env):
            sem, category = await srv._acquire_tool_semaphore(
                "run_project_test_script", body, "holder-op")
            assert category == self.CATEGORY
            started = time.time()
            with self.assertRaises(srv.ToolAdmissionOverloaded) as caught:
                await srv._acquire_tool_semaphore(
                    "run_project_test_script", body, "waiter-op")
            elapsed = time.time() - started
            exc = caught.exception
            msg = str(exc)
            assert exc.timed_out is True
            assert "timed out after 1s waiting for the test slot" in msg
            assert "holder=holder-op" in msg
            assert "held_for=" in msg
            assert "is full" not in msg
            assert elapsed >= 0.9  # the wait bound itself is unchanged
            payload = exc.as_payload()
            assert payload["error_name"] == "TOOL_QUEUE_FULL"
            assert payload["retryable"] is True
            assert payload["retry_after_seconds"] == 1
            assert payload["ca_next_action"] == "retry_after_tool_queue_capacity_frees"
            assert payload["admission"]["holder_op_id"] == "holder-op"
            assert payload["admission"]["waiters"] == 1  # counting unchanged
            assert payload["admission"]["queue_rejected"] == 1
            srv._release_tool_semaphore(sem, category, "holder-op")

    async def test_immediate_queue_full_raise_keeps_is_full(self):
        body = {}
        env = {"ORCH_SEM_TEST": "1", "ORCH_QUEUE_TEST": "1"}
        with mock.patch.dict(os.environ, env):
            sem, category = await srv._acquire_tool_semaphore(
                "run_project_test_script", body, "holder-op")
            waiter = asyncio.create_task(srv._acquire_tool_semaphore(
                "run_project_test_script", body, "waiter-op"))
            await self._wait_until(
                lambda: srv._SEMAPHORE_WAITERS.get(category) == 1)
            with self.assertRaises(srv.ToolAdmissionOverloaded) as caught:
                await srv._acquire_tool_semaphore(
                    "run_project_test_script", body, "overflow-op")
            exc = caught.exception
            assert exc.timed_out is False
            assert str(exc) == "tool admission queue 'test' is full (1/1)"
            payload = exc.as_payload()
            assert payload["error_name"] == "TOOL_QUEUE_FULL"
            assert payload["retryable"] is True
            assert payload["retry_after_seconds"] == 1
            assert payload["ca_next_action"] == "retry_after_tool_queue_capacity_frees"
            srv._release_tool_semaphore(sem, category, "holder-op")
            waiter_sem, waiter_category = await waiter
            srv._release_tool_semaphore(waiter_sem, waiter_category, "waiter-op")
