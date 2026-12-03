from __future__ import annotations

import asyncio
import os
import threading
import unittest
from unittest import mock

import orchestrator.server.executor_lanes as executor_lanes
from orchestrator.server.executor_lanes import (
    ExecutorLane,
    ExecutorLaneClosed,
    ExecutorLaneOverloaded,
    executor_lane_status,
    get_executor_lane,
    run_in_executor_lane,
    shutdown_executor_lanes,
)


class ExecutorLaneTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        await shutdown_executor_lanes(drain_timeout=1)
        executor_lanes._reset_executor_lanes_for_tests()

    async def asyncTearDown(self) -> None:
        await shutdown_executor_lanes(drain_timeout=1)
        executor_lanes._reset_executor_lanes_for_tests()

    async def _wait_until(self, predicate, timeout: float = 1.0) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not predicate():
            if loop.time() >= deadline:
                self.fail("condition was not reached before timeout")
            await asyncio.sleep(0.005)

    async def test_capacity_rejects_without_unbounded_wait_and_metrics_are_exact(self):
        lane = ExecutorLane("unit_capacity", max_workers=1, max_queue=1)
        release = threading.Event()

        def blocker():
            release.wait(2)
            return "first"

        first = asyncio.create_task(lane.run(blocker))
        await self._wait_until(lambda: lane.status()["active"] == 1)
        second = asyncio.create_task(lane.run(lambda: "second"))
        await self._wait_until(lambda: lane.status()["queued"] == 1)

        with self.assertRaises(ExecutorLaneOverloaded):
            await lane.run(lambda: "overflow")

        status = lane.status()
        self.assertEqual(status["capacity"], 2)
        self.assertEqual(status["active"], 1)
        self.assertEqual(status["queued"], 1)
        self.assertEqual(status["rejected"], 1)
        self.assertEqual(status["high_watermark"], 2)

        release.set()
        self.assertEqual(await first, "first")
        self.assertEqual(await second, "second")
        await self._wait_until(lambda: lane.status()["completed"] == 2)
        final = lane.status()
        self.assertEqual(final["active"], 0)
        self.assertEqual(final["queued"], 0)
        self.assertEqual(final["submitted"], 2)
        await lane.close(drain_timeout=1)

    async def test_queue_wait_deadline_rejects_without_running_work(self):
        # WHY: admitted work must fail fast rather than wait indefinitely.
        lane = ExecutorLane("unit_deadline", max_workers=1, max_queue=1, queue_wait_timeout=0.05)
        release = threading.Event()
        ran = threading.Event()
        first = asyncio.create_task(lane.run(lambda: release.wait(2)))
        await self._wait_until(lambda: lane.status()["active"] == 1)
        try:
            with self.assertRaises(executor_lanes.ExecutorLaneQueueWaitExceeded) as caught:
                await lane.run(lambda: ran.set())
            payload = caught.exception.as_payload()
            self.assertEqual(payload["reason"], "queue_wait_budget_exceeded")
            self.assertEqual(payload["error_name"], "LANE_QUEUE_WAIT_EXCEEDED")
            self.assertFalse(ran.is_set())
            status = lane.status()
            self.assertEqual(status["rejection_counts"]["queue_wait_budget_exceeded"], 1)
            self.assertGreaterEqual(status["max_queue_wait_ms"], 40)
        finally:
            release.set()
            await first
            await lane.close(drain_timeout=1)

    async def test_caller_cancellation_is_distinct_from_overload(self):
        lane = ExecutorLane("unit_cancel", max_workers=1, max_queue=1, queue_wait_timeout=1)
        release = threading.Event()
        first = asyncio.create_task(lane.run(lambda: release.wait(2)))
        await self._wait_until(lambda: lane.status()["active"] == 1)
        queued = asyncio.create_task(lane.run(lambda: "never"))
        await self._wait_until(lambda: lane.status()["queued"] == 1)
        queued.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await queued
        status = lane.status()
        self.assertEqual(status["rejection_counts"]["caller_cancelled"], 1)
        self.assertEqual(status["rejection_counts"]["queue_wait_budget_exceeded"], 0)
        release.set()
        await first
        await lane.close(drain_timeout=1)

    async def test_shutdown_cancellation_is_not_caller_cancellation(self):
        # WHY: executor shutdown owns cancellation of queued work; the caller did not cancel it.
        lane = ExecutorLane("unit_shutdown_cancel", max_workers=1, max_queue=1, queue_wait_timeout=1)
        release = threading.Event()
        first = asyncio.create_task(lane.run(lambda: release.wait(2)))
        await self._wait_until(lambda: lane.status()["active"] == 1)
        queued = asyncio.create_task(lane.run(lambda: "never"))
        await self._wait_until(lambda: lane.status()["queued"] == 1)
        try:
            close_result = await lane.close(drain_timeout=0)
            self.assertFalse(close_result["drained"])
            with self.assertRaises(ExecutorLaneClosed) as caught:
                await queued
            self.assertEqual(caught.exception.error_name, "EXECUTOR_SHUTTING_DOWN")
            await self._wait_until(lambda: lane.status()["cancelled"] == 1)
            status = lane.status()
            self.assertEqual(status["caller_cancelled"], 0)
            self.assertEqual(status["rejection_counts"]["caller_cancelled"], 0)
        finally:
            release.set()
            await first

    async def test_service_time_and_full_rejection_reason_metrics(self):
        lane = ExecutorLane("unit_metrics", max_workers=1, max_queue=0, queue_wait_timeout=1)
        release = threading.Event()
        first = asyncio.create_task(lane.run(lambda: release.wait(2)))
        await self._wait_until(lambda: lane.status()["active"] == 1)
        with self.assertRaises(ExecutorLaneOverloaded) as caught:
            await lane.run(lambda: None)
        self.assertEqual(caught.exception.as_payload()["reason"], "lane_full_at_submission")
        release.set()
        await first
        status = lane.status()
        self.assertEqual(status["rejection_counts"]["lane_full_at_submission"], 1)
        self.assertGreaterEqual(status["max_service_time_ms"], 0)
        await lane.close(drain_timeout=1)

    async def test_lanes_are_isolated(self):
        slow = ExecutorLane("unit_slow", max_workers=1, max_queue=1)
        fast = ExecutorLane("unit_fast", max_workers=1, max_queue=1)
        release = threading.Event()

        slow_task = asyncio.create_task(slow.run(lambda: release.wait(2)))
        await self._wait_until(lambda: slow.status()["active"] == 1)
        try:
            self.assertEqual(
                await asyncio.wait_for(fast.run(lambda: "fast"), timeout=0.25),
                "fast",
            )
        finally:
            release.set()
            await slow_task
            await slow.close(drain_timeout=1)
            await fast.close(drain_timeout=1)

    async def test_close_rejects_new_work_and_drains_accepted_work(self):
        lane = ExecutorLane("unit_close", max_workers=1, max_queue=1)
        release = threading.Event()
        first = asyncio.create_task(lane.run(lambda: release.wait(2)))
        await self._wait_until(lambda: lane.status()["active"] == 1)
        second = asyncio.create_task(lane.run(lambda: "queued"))
        await self._wait_until(lambda: lane.status()["queued"] == 1)

        closing = asyncio.create_task(lane.close(drain_timeout=1))
        await self._wait_until(lambda: not lane.status()["accepting"])
        with self.assertRaises(ExecutorLaneClosed):
            await lane.run(lambda: "late")

        release.set()
        await first
        self.assertEqual(await second, "queued")
        close_result = await closing
        self.assertTrue(close_result["drained"])
        self.assertEqual(lane.status()["active"], 0)
        self.assertEqual(lane.status()["queued"], 0)

    def test_status_is_observational_and_lazy_creation_still_works(self):
        self.assertEqual(executor_lanes._LANES, {})

        rows = {row["name"]: row for row in executor_lane_status()}

        # WHY: a health/status read must not allocate six pools or defeat lazy startup.
        self.assertEqual(executor_lanes._LANES, {})
        self.assertEqual(set(rows), set(executor_lanes._LANE_DEFAULTS))
        self.assertTrue(all(row["accepting"] for row in rows.values()))
        self.assertTrue(all(not row["registry_closing"] for row in rows.values()))

        lane = get_executor_lane("git")
        self.assertIs(executor_lanes._LANES["git"], lane)
        self.assertEqual(set(executor_lanes._LANES), {"git"})

    async def test_registry_shutdown_is_terminal_and_late_rejects_are_structured(self):
        original = get_executor_lane("read_io")
        rows = await shutdown_executor_lanes(drain_timeout=1)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["drained"])
        registry_keys = set(executor_lanes._LANES)

        # WHY: a closed lane must never be silently replaced by a fresh executor.
        with self.assertRaises(ExecutorLaneClosed) as get_error:
            get_executor_lane("read_io")
        self.assertIs(executor_lanes._LANES["read_io"], original)

        get_payload = get_error.exception.as_payload()
        self.assertEqual(get_payload["error_name"], "EXECUTOR_SHUTTING_DOWN")
        self.assertFalse(get_payload["retryable"])
        self.assertEqual(get_payload["ca_next_action"], "wait_for_orchestrator_restart")
        self.assertTrue(get_payload["executor"]["registry_closing"])

        # WHY: an uncreated lane requested after shutdown must reject without a pool.
        with self.assertRaises(ExecutorLaneClosed) as run_error:
            await run_in_executor_lane("command", lambda: "late")
        run_payload = run_error.exception.as_payload()
        self.assertEqual(run_payload["error_name"], "EXECUTOR_SHUTTING_DOWN")
        self.assertEqual(run_payload["executor_lane"], "command")
        self.assertTrue(run_payload["executor"]["registry_closing"])
        self.assertEqual(set(executor_lanes._LANES), registry_keys)
        self.assertNotIn("command", executor_lanes._LANES)

        executor_lane_status()
        self.assertEqual(set(executor_lanes._LANES), registry_keys)

    async def test_registry_shutdown_drains_work_accepted_before_gate(self):
        release = threading.Event()

        def accepted_work():
            release.wait(2)
            return "accepted"

        accepted = asyncio.create_task(run_in_executor_lane("test", accepted_work))
        await self._wait_until(
            lambda: get_executor_lane("test").status()["active"] == 1
        )
        closing = asyncio.create_task(shutdown_executor_lanes(drain_timeout=1))
        try:
            await self._wait_until(lambda: executor_lanes._LANES_CLOSING)

            # WHY: shutdown closes admission first but waits for already accepted work.
            self.assertFalse(closing.done())
            with self.assertRaises(ExecutorLaneClosed):
                await run_in_executor_lane("test", lambda: "late")

            release.set()
            self.assertEqual(await accepted, "accepted")
            rows = await closing
        finally:
            release.set()
            if not accepted.done():
                await accepted
            if not closing.done():
                await closing

        row = next(item for item in rows if item["name"] == "test")
        self.assertTrue(row["drained"])
        self.assertEqual(row["submitted"], 1)
        self.assertEqual(row["completed"], 1)
        self.assertEqual(row["active"], 0)
        self.assertEqual(row["queued"], 0)

    def test_default_lane_configuration_and_status_shape(self):
        baseline = {
            "read_io": 12,
            "command": 4,
            "test": 2,
            "git": 4,
            "backup": 1,
            "council_provider": 8,
        }
        expected = {
            name: int(os.environ.get(f"ORCH_EXEC_{name.upper()}_WORKERS", str(workers)))
            for name, workers in baseline.items()
        }
        rows = {row["name"]: row for row in executor_lane_status()}
        for name, workers in expected.items():
            lane = get_executor_lane(name)
            self.assertEqual(lane.max_workers, workers)
            self.assertEqual(rows[name]["max_workers"], workers)
            for key in (
                "active", "queued", "capacity", "submitted", "completed",
                "rejected", "failed", "high_watermark", "oldest_wait_ms",
                "accepting", "registry_closing",
            ):
                self.assertIn(key, rows[name])
    async def test_fc22_lane_wait_reaches_dict_payload_when_queued(self):
        # F-C22: a real queue wait must ride the returned dict payload so the
        # dispatcher can persist events.queue_wait_ms (was NULL on this path).
        lane = ExecutorLane("unit_fc22_wait", max_workers=1, max_queue=2)
        executor_lanes._LANE_DEFAULTS["unit_fc22_wait"] = (1, 2)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS["unit_fc22_wait"] = 5.0
        executor_lanes._LANES["unit_fc22_wait"] = lane
        # F-C22 tests exercise the LANE queue, not fair-admission quotas:
        # disable admission so concurrent anonymous callers can queue.
        _fc22_env = mock.patch.dict(os.environ, {"ORCH_FAIR_ADMISSION_ENABLED": "0",
                                                 "ORCH_GLOBAL_CAP_ENABLED": "0"}, clear=False)
        _fc22_env.start()
        self.addCleanup(_fc22_env.stop)
        release = threading.Event()
        first = asyncio.create_task(lane.run(lambda: release.wait(2)))
        await self._wait_until(lambda: lane.status()["active"] == 1)
        task = asyncio.create_task(run_in_executor_lane("unit_fc22_wait", lambda: {"ok": True}))
        await self._wait_until(lambda: lane.status()["queued"] == 1)
        await asyncio.sleep(0.06)
        release.set()
        await first
        payload = await task
        self.assertIsInstance(payload, dict)
        self.assertIn("queue_wait_ms", payload)
        self.assertGreater(payload["queue_wait_ms"], 0)
        await lane.close(drain_timeout=1)
        executor_lanes._LANE_DEFAULTS.pop("unit_fc22_wait", None)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS.pop("unit_fc22_wait", None)

    async def test_fc22_no_queue_no_stamp_and_existing_value_wins(self):
        # Positive control: an unqueued call carries no queue_wait_ms stamp;
        # a tool that already reports its own value is never overwritten.
        lane = ExecutorLane("unit_fc22_clean", max_workers=1, max_queue=1)
        executor_lanes._LANE_DEFAULTS["unit_fc22_clean"] = (1, 1)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS["unit_fc22_clean"] = 5.0
        executor_lanes._LANES["unit_fc22_clean"] = lane
        # F-C22 tests exercise the LANE queue, not fair-admission quotas:
        # disable admission so concurrent anonymous callers can queue.
        _fc22_env = mock.patch.dict(os.environ, {"ORCH_FAIR_ADMISSION_ENABLED": "0",
                                                 "ORCH_GLOBAL_CAP_ENABLED": "0"}, clear=False)
        _fc22_env.start()
        self.addCleanup(_fc22_env.stop)
        payload = await run_in_executor_lane("unit_fc22_clean", lambda: {"ok": True})
        self.assertNotIn("queue_wait_ms", payload)
        own = await run_in_executor_lane(
            "unit_fc22_clean", lambda: {"ok": True, "queue_wait_ms": 777})
        self.assertEqual(own["queue_wait_ms"], 777)
        await lane.close(drain_timeout=1)
        executor_lanes._LANE_DEFAULTS.pop("unit_fc22_clean", None)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS.pop("unit_fc22_clean", None)

    async def test_fc22_concurrent_callers_get_own_wait(self):
        # Attribution: two concurrent queued callers must not share one value.
        lane = ExecutorLane("unit_fc22_two", max_workers=1, max_queue=3)
        executor_lanes._LANE_DEFAULTS["unit_fc22_two"] = (1, 3)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS["unit_fc22_two"] = 5.0
        executor_lanes._LANES["unit_fc22_two"] = lane
        # F-C22 tests exercise the LANE queue, not fair-admission quotas:
        # disable admission so concurrent anonymous callers can queue.
        _fc22_env = mock.patch.dict(os.environ, {"ORCH_FAIR_ADMISSION_ENABLED": "0",
                                                 "ORCH_GLOBAL_CAP_ENABLED": "0"}, clear=False)
        _fc22_env.start()
        self.addCleanup(_fc22_env.stop)
        release = threading.Event()
        first = asyncio.create_task(lane.run(lambda: release.wait(2)))
        await self._wait_until(lambda: lane.status()["active"] == 1)
        t_a = asyncio.create_task(run_in_executor_lane("unit_fc22_two", lambda: {"who": "a"}))
        await self._wait_until(lambda: lane.status()["queued"] == 1)
        await asyncio.sleep(0.05)
        t_b = asyncio.create_task(run_in_executor_lane("unit_fc22_two", lambda: {"who": "b"}))
        await self._wait_until(lambda: lane.status()["queued"] == 2)
        await asyncio.sleep(0.05)
        release.set()
        await first
        pa, pb = await t_a, await t_b
        self.assertEqual(pa["who"], "a")
        self.assertEqual(pb["who"], "b")
        self.assertGreater(pa["queue_wait_ms"], 0)
        self.assertGreater(pb["queue_wait_ms"], 0)
        self.assertNotEqual(pa["queue_wait_ms"], pb["queue_wait_ms"])
        await lane.close(drain_timeout=1)
        executor_lanes._LANE_DEFAULTS.pop("unit_fc22_two", None)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS.pop("unit_fc22_two", None)

    async def test_audit_c22_max_metric_preserved(self):
        # CR-C22 r2 (auditor assertion audit_C22_max_metric_preserved):
        # a successful queued call's wait must also update max_queue_wait_ms.
        lane = ExecutorLane("unit_r2_max", max_workers=1, max_queue=4)
        executor_lanes._LANE_DEFAULTS["unit_r2_max"] = (1, 4)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS["unit_r2_max"] = 5.0
        executor_lanes._LANES["unit_r2_max"] = lane
        _env = mock.patch.dict(os.environ, {"ORCH_FAIR_ADMISSION_ENABLED": "0", "ORCH_GLOBAL_CAP_ENABLED": "0"}, clear=False)
        _env.start()
        self.addCleanup(_env.stop)
        release = threading.Event()
        t0 = asyncio.create_task(lane.run(lambda: release.wait(2)))
        await self._wait_until(lambda: lane.status()["active"] == 1)
        t = asyncio.create_task(run_in_executor_lane("unit_r2_max", lambda: {"ok": True}))
        await self._wait_until(lambda: lane.status()["queued"] == 1)
        await asyncio.sleep(0.1)
        release.set()
        await t0
        payload = await t
        status = lane.status()
        self.assertGreater(payload["queue_wait_ms"], 0)
        self.assertGreaterEqual(status["max_queue_wait_ms"], payload["queue_wait_ms"] - 1)
        await lane.close(drain_timeout=1)
        executor_lanes._LANE_DEFAULTS.pop("unit_r2_max", None)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS.pop("unit_r2_max", None)

    async def test_audit_c22_failed_completed_tasks_not_retained(self):
        # CR-C22 r2 (auditor assertion audit_C22_failed_completed_tasks_not_retained):
        # calls that raise after starting must not leave their owner task in
        # _last_wait_by_caller; attribution for later successful calls stays correct.
        lane = ExecutorLane("unit_r2_fail", max_workers=1, max_queue=4)
        executor_lanes._LANE_DEFAULTS["unit_r2_fail"] = (1, 4)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS["unit_r2_fail"] = 5.0
        executor_lanes._LANES["unit_r2_fail"] = lane
        _env = mock.patch.dict(os.environ, {"ORCH_FAIR_ADMISSION_ENABLED": "0", "ORCH_GLOBAL_CAP_ENABLED": "0"}, clear=False)
        _env.start()
        self.addCleanup(_env.stop)

        def boom():
            raise ValueError("EXPECTED")

        prior = set(lane._last_wait_by_caller)
        for _ in range(4):
            with self.assertRaises(ValueError):
                await asyncio.create_task(run_in_executor_lane("unit_r2_fail", boom))
        added = set(lane._last_wait_by_caller) - prior
        self.assertEqual(len(added), 0)
        # attribution still works afterwards: a queued success stamps its own wait
        release = threading.Event()
        t0 = asyncio.create_task(lane.run(lambda: release.wait(2)))
        await self._wait_until(lambda: lane.status()["active"] == 1)
        t = asyncio.create_task(run_in_executor_lane("unit_r2_fail", lambda: {"ok": True}))
        await self._wait_until(lambda: lane.status()["queued"] == 1)
        await asyncio.sleep(0.06)
        release.set()
        await t0
        payload = await t
        self.assertGreater(payload["queue_wait_ms"], 0)
        # direct lane.run callers (t0) never take their entry -- only
        # run_in_executor_lane does; assert no FAILED caller is retained.
        self.assertNotIn(t, lane._last_wait_by_caller)
        self.assertEqual(len(added), 0)
        await lane.close(drain_timeout=1)
        executor_lanes._LANE_DEFAULTS.pop("unit_r2_fail", None)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS.pop("unit_r2_fail", None)
    async def test_audit_c22_cancelled_callers_not_retained(self):
        # CR-C22 r3 (auditor probe cancelled_wrapper_tasks_retained): queue 4
        # callers behind a blocker, cancel each before the executor starts;
        # after drain+close no completed/cancelled Task may stay referenced
        # in _wait_owner_by_work or _last_wait_by_caller.
        lane = ExecutorLane('unit_r3_cancel', max_workers=1, max_queue=8, queue_wait_timeout=2)
        executor_lanes._LANE_DEFAULTS['unit_r3_cancel'] = (1, 8)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS['unit_r3_cancel'] = 2.0
        executor_lanes._LANES['unit_r3_cancel'] = lane
        _env = mock.patch.dict(os.environ, {'ORCH_FAIR_ADMISSION_ENABLED': '0', 'ORCH_GLOBAL_CAP_ENABLED': '0'}, clear=False)
        _env.start()
        self.addCleanup(_env.stop)
        release = threading.Event()
        first = asyncio.create_task(lane.run(lambda: release.wait(2)))
        await self._wait_until(lambda: lane.status()['active'] == 1)
        for _ in range(4):
            t = asyncio.create_task(run_in_executor_lane('unit_r3_cancel', lambda: {'ok': True}))
            await self._wait_until(lambda: lane.status()['queued'] == 1)
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t
        await asyncio.sleep(0.02)
        # CR-C22 r3: the per-call cancel cleanup must already have dropped the
        # owner registrations BEFORE close (close sweep is a backstop, not the
        # primary cleanup). Assert here so a mutant that only relies on the
        # close sweep is still killed.
        self.assertEqual(len(lane._wait_owner_by_work), 0)
        release.set()
        await first
        await lane.close(drain_timeout=1)
        self.assertEqual(len(lane._wait_owner_by_work), 0)
        self.assertEqual(len(lane._last_wait_by_caller), 0)
        executor_lanes._LANE_DEFAULTS.pop('unit_r3_cancel', None)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS.pop('unit_r3_cancel', None)

    async def test_audit_c22_direct_run_exception_not_retained(self):
        # CR-C22 r3 (auditor probe direct_run_exception_cleanup): direct
        # ExecutorLane.run() callers that raise must not accumulate in
        # _last_wait_by_caller (only the wrapper used to take entries).
        lane = ExecutorLane('unit_r3_direct', max_workers=1, max_queue=4)
        executor_lanes._LANE_DEFAULTS['unit_r3_direct'] = (1, 4)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS['unit_r3_direct'] = 5.0
        executor_lanes._LANES['unit_r3_direct'] = lane
        _env = mock.patch.dict(os.environ, {'ORCH_FAIR_ADMISSION_ENABLED': '0', 'ORCH_GLOBAL_CAP_ENABLED': '0'}, clear=False)
        _env.start()
        self.addCleanup(_env.stop)

        def boom():
            raise ValueError('DIRECT')

        prior = set(lane._last_wait_by_caller)
        for _ in range(3):
            with self.assertRaises(ValueError):
                await asyncio.create_task(lane.run(boom))
        added = set(lane._last_wait_by_caller) - prior
        self.assertEqual(len(added), 0)
        await lane.close(drain_timeout=1)
        self.assertEqual(len(lane._wait_owner_by_work), 0)
        self.assertEqual(len(lane._last_wait_by_caller), 0)
        executor_lanes._LANE_DEFAULTS.pop('unit_r3_direct', None)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS.pop('unit_r3_direct', None)
    async def test_audit_c22_direct_cancel_after_start_not_retained(self):
        # CR-C22 r4 (auditor AUDIT-C22-4): call ExecutorLane.run() DIRECTLY, wait
        # for the worker to start, cancel the caller Task, let the worker finish
        # successfully. After drain (BEFORE close) no completed/cancelled owner
        # may stay in _last_wait_by_caller; the close sweep must not be the
        # primary cleanup. Attribution for a later live wrapper call stays correct.
        lane = ExecutorLane('unit_r4_cancel_active', max_workers=1, max_queue=8, queue_wait_timeout=2)
        executor_lanes._LANE_DEFAULTS['unit_r4_cancel_active'] = (1, 8)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS['unit_r4_cancel_active'] = 2.0
        executor_lanes._LANES['unit_r4_cancel_active'] = lane
        _env = mock.patch.dict(os.environ, {'ORCH_FAIR_ADMISSION_ENABLED': '0', 'ORCH_GLOBAL_CAP_ENABLED': '0'}, clear=False)
        _env.start()
        self.addCleanup(_env.stop)
        started = threading.Event()
        release = threading.Event()

        def work():
            started.set()
            release.wait(2)
            return {'ok': True}

        for _ in range(4):
            started.clear()
            t = asyncio.create_task(lane.run(work))
            await self._wait_until(lambda: started.is_set())
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t
            release.set()
            await asyncio.sleep(0.02)
            release.clear()
        # drain: worker finished all 4; BEFORE close the map must be clean
        await asyncio.sleep(0.02)
        self.assertEqual(len(lane._wait_owner_by_work), 0)
        done_retained = [o for o in lane._last_wait_by_caller if getattr(o, 'done''', lambda: False)()]
        self.assertEqual(len(done_retained), 0)
        self.assertEqual(len(lane._last_wait_by_caller), 0)
        await lane.close(drain_timeout=1)
        executor_lanes._LANE_DEFAULTS.pop('unit_r4_cancel_active', None)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS.pop('unit_r4_cancel_active', None)

    async def test_audit_c22_caught_cancel_late_not_retained(self):
        # CR-C22 r5 (AUDIT-C22-4 caught_cancel_late): direct lane.run() caller
        # catches CancelledError and finishes AFTER the worker. BEFORE close
        # no done/cancelled owner may stay in _last_wait_by_caller.
        lane = ExecutorLane('unit_r5_caught', max_workers=1, max_queue=8, queue_wait_timeout=2)
        executor_lanes._LANE_DEFAULTS['unit_r5_caught'] = (1, 8)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS['unit_r5_caught'] = 2.0
        executor_lanes._LANES['unit_r5_caught'] = lane
        _env = mock.patch.dict(os.environ, {'ORCH_FAIR_ADMISSION_ENABLED': '0', 'ORCH_GLOBAL_CAP_ENABLED': '0'}, clear=False)
        _env.start()
        self.addCleanup(_env.stop)
        started = threading.Event()
        release = threading.Event()
        caught = []

        def work():
            started.set()
            release.wait(2)
            return 7

        async def caller():
            try:
                await lane.run(work)
            except asyncio.CancelledError:
                caught.append(True)
                await asyncio.sleep(0.08)

        tasks = []
        for _ in range(4):
            started.clear()
            t = asyncio.create_task(caller())
            tasks.append(t)
            await self._wait_until(lambda: started.is_set())
            t.cancel()
            await asyncio.sleep(0.005)
            release.set()
            await asyncio.sleep(0.02)
            release.clear()
        await asyncio.gather(*tasks)
        await asyncio.sleep(0.02)
        self.assertEqual(len(caught), 4)
        self.assertEqual(len(lane._wait_owner_by_work), 0)
        done_retained = [o for o in lane._last_wait_by_caller if getattr(o, 'done', lambda: False)()]
        self.assertEqual(len(done_retained), 0)
        self.assertEqual(len(lane._last_wait_by_caller), 0)
        await lane.close(drain_timeout=1)
        self.assertEqual(len(lane._last_wait_by_caller), 0)
        # CR-C22 r6: no armed-cleanup state may outlive close (backstop).
        self.assertEqual(len(lane._fc22_armed), 0)
        executor_lanes._LANE_DEFAULTS.pop('unit_r5_caught', None)
        executor_lanes._LANE_QUEUE_WAIT_DEFAULTS.pop('unit_r5_caught', None)

    async def test_audit_c22_direct_success_attribution_kept_until_take(self):
        # CR-C22 r5 (acceptance c): direct SUCCESS caller tasks keep their
        # wait entry until take_queue_wait_ms; take returns the value and
        # removes the entry. Design attribution, not a leak.
        lane = ExecutorLane('unit_r5_success', max_workers=1, max_queue=8)
        tasks = [asyncio.create_task(lane.run(lambda: 123)) for _ in range(4)]
        results = await asyncio.gather(*tasks)
        await asyncio.sleep(0.05)
        self.assertEqual(results, [123, 123, 123, 123])
        self.assertEqual(len(lane._wait_owner_by_work), 0)
        self.assertEqual(len(lane._last_wait_by_caller), 4)
        taken = [lane.take_queue_wait_ms(t) for t in tasks]
        self.assertEqual(len(taken), 4)
        for v in taken:
            self.assertIsNotNone(v)
            self.assertGreaterEqual(v, 0.0)
        self.assertEqual(len(lane._last_wait_by_caller), 0)
        await lane.close(drain_timeout=1)

    async def test_audit_c22_repeated_run_cancel_not_stacked(self):
        # CR-C22 r6 (AUDIT-C22-5): ONE caller task runs lane.run() sequentially
        # N times; cancel() afterwards must return normally (no RecursionError),
        # with no accumulated done-callbacks or armed entries.
        lane = ExecutorLane('unit_r6_repeat', max_workers=1, max_queue=2)
        ready = asyncio.Event()
        gate = asyncio.Event()
        n = 1400

        async def caller():
            for _ in range(n):
                await lane.run(lambda: None)
            ready.set()
            await gate.wait()

        task = asyncio.create_task(caller())
        original_cancel = task.cancel
        await asyncio.wait_for(ready.wait(), 120)
        # CR-C22 r7: the LAST run's untaken SUCCESS entry legitimately keeps
        # ONE done-callback + ONE armed registration (post-SUCCESS cancel
        # contract). Bounded at 1, never N. cancel() must still return True.
        self.assertLessEqual(len(task._callbacks or []), 1)
        self.assertLessEqual(len(lane._fc22_armed), 1)
        result = task.cancel('probe')
        self.assertTrue(result)
        if not task.done():
            original_cancel('cleanup')
        outcome = await asyncio.gather(task, return_exceptions=True)
        self.assertIsInstance(outcome[0], asyncio.CancelledError)
        await lane.close(drain_timeout=1)
        self.assertEqual(len(lane._fc22_armed), 0)
        self.assertEqual(len(lane._last_wait_by_caller), 0)

    async def test_audit_c22_caught_uncancel_late_attribution_kept(self):
        # CR-C22 r6: a caller that catches CancelledError and uncancel()s is a
        # live consumer again; its wait entry stays until take (auditor
        # caught_uncancel_late contract).
        lane = ExecutorLane('unit_r6_uncancel', max_workers=1, max_queue=8, queue_wait_timeout=2)
        started = threading.Event()
        release = threading.Event()
        caught = []

        def work():
            started.set()
            release.wait(2)
            return 7

        async def caller():
            try:
                return await lane.run(work)
            except asyncio.CancelledError:
                caught.append(True)
                asyncio.current_task().uncancel()
                await asyncio.sleep(0.09)

        tasks = []
        for _ in range(4):
            started.clear()
            t = asyncio.create_task(caller())
            tasks.append(t)
            await self._wait_until(lambda: started.is_set())
            t.cancel()
            await asyncio.sleep(0.005)
            release.set()
            await asyncio.sleep(0.02)
            release.clear()
        await asyncio.gather(*tasks)
        await asyncio.sleep(0.02)
        self.assertEqual(len(caught), 4)
        self.assertEqual(len(lane._last_wait_by_caller), 4)
        taken = [lane.take_queue_wait_ms(t) for t in tasks]
        for v in taken:
            self.assertIsNotNone(v)
        self.assertEqual(len(lane._last_wait_by_caller), 0)
        await lane.close(drain_timeout=1)
        self.assertEqual(len(lane._fc22_armed), 0)


    async def test_audit_c22_cross_lane_cancel_cycles_not_stacked(self):
        # CR-C22 r7 (AUDIT-C22-6): ONE task, TWO fixed lanes, cycle
        # cancel -> catch -> run A/B -> uncancel -> run A/B. After N cycles
        # the cancel method must be the ORIGINAL (chain depth 0) and a real
        # cancel() must return normally.
        a = ExecutorLane('unit_r7_A', max_workers=1, max_queue=2)
        b = ExecutorLane('unit_r7_B', max_workers=1, max_queue=2)
        ready = asyncio.Event()
        hold = asyncio.Event()
        box = {}

        def chain_depth(f):
            n = 0
            seen = set()
            while getattr(getattr(f, '__code__', None), 'co_name', None) == '_fc22_cancel' and id(f) not in seen:
                seen.add(id(f))
                v = dict(zip(f.__code__.co_freevars, [x.cell_contents for x in f.__closure__]))
                f = v['_orig_cancel']
                n += 1
            return n

        async def caller():
            t = asyncio.current_task()
            box['original'] = t.cancel
            for _ in range(150):
                t.cancel('new-cycle')
                try:
                    await asyncio.sleep(0)
                except asyncio.CancelledError:
                    pass
                for l in (a, b):
                    await l.run(lambda: 1)
                    l.take_queue_wait_ms(t)
                t.uncancel()
                for l in (a, b):
                    await l.run(lambda: 2)
                    l.take_queue_wait_ms(t)
            box['depth'] = chain_depth(t.cancel)
            box['restored'] = t.cancel == box['original']
            ready.set()
            await hold.wait()

        t = asyncio.create_task(caller())
        await asyncio.wait_for(ready.wait(), 120)
        self.assertEqual(box['depth'], 0)
        self.assertTrue(box['restored'])
        self.assertEqual(len(t._callbacks or []), 0)
        result = t.cancel('external-after-cycles')
        self.assertTrue(result)
        hold.set()
        await asyncio.gather(t, return_exceptions=True)
        await a.close(drain_timeout=1)
        await b.close(drain_timeout=1)
        self.assertEqual(len(a._fc22_armed), 0)
        self.assertEqual(len(b._fc22_armed), 0)

    async def test_audit_c22_post_success_cancel_untaken_clean_before_close(self):
        # CR-C22 r7 (AUDIT-C22-7): direct SUCCESS, entry NOT taken, external
        # cancel afterwards -> entry must be gone BEFORE close (no consumer).
        lane = ExecutorLane('unit_r7_post', max_workers=1, max_queue=2)
        ready = asyncio.Event()
        hold = asyncio.Event()

        async def caller():
            await lane.run(lambda: 7)
            ready.set()
            await hold.wait()

        t = asyncio.create_task(caller())
        await ready.wait()
        self.assertEqual(len(lane._last_wait_by_caller), 1)
        ret = t.cancel('after-success')
        self.assertTrue(ret)
        await asyncio.gather(t, return_exceptions=True)
        await asyncio.sleep(0.04)
        self.assertTrue(t.cancelled())
        self.assertEqual(len(lane._wait_owner_by_work), 0)
        self.assertEqual(len(lane._last_wait_by_caller), 0)
        self.assertEqual(len(lane._fc22_armed), 0)
        await lane.close(drain_timeout=1)


    async def test_audit_c22_multi_lane_untaken_cancel_clean_before_close(self):
        # CR-C22 r8 (AUDIT-C22-8): ONE task, SUCCESS on 3 fixed lanes, NO take;
        # external cancel must clean EVERY lane's untaken entry BEFORE close.
        lanes = [ExecutorLane('unit_r8_multi' + str(i), max_workers=1, max_queue=2) for i in range(3)]
        ready = asyncio.Event()
        hold = asyncio.Event()

        async def caller():
            for l in lanes:
                await l.run(lambda: 77)
            ready.set()
            await hold.wait()

        t = asyncio.create_task(caller())
        await asyncio.wait_for(ready.wait(), 10)
        for l in lanes:
            self.assertEqual(len(l._last_wait_by_caller), 1)
        ret = t.cancel('post-many-successes')
        self.assertTrue(ret)
        await asyncio.gather(t, return_exceptions=True)
        await asyncio.sleep(0.04)
        self.assertTrue(t.cancelled())
        for l in lanes:
            self.assertEqual(len(l._wait_owner_by_work), 0)
            self.assertEqual(len(l._last_wait_by_caller), 0)
            self.assertEqual(len(l._fc22_armed), 0)
        for l in reversed(lanes):
            await l.close(drain_timeout=1)

    async def test_audit_c22_multi_lane_live_caller_keeps_until_take(self):
        # CR-C22 r8: a LIVE caller with untaken entries on several lanes keeps
        # them until take (SUCCESS keep-until-take contract, multi-lane).
        lanes = [ExecutorLane('unit_r8_live' + str(i), max_workers=1, max_queue=2) for i in range(3)]

        async def caller():
            me = asyncio.current_task()
            for l in lanes:
                await l.run(lambda: 5)
            return [l.take_queue_wait_ms(me) for l in lanes]

        taken = await asyncio.create_task(caller())
        self.assertEqual(len(taken), 3)
        for v in taken:
            self.assertIsNotNone(v)
        for l in lanes:
            self.assertEqual(len(l._last_wait_by_caller), 0)
            self.assertEqual(len(l._fc22_armed), 0)
            await l.close(drain_timeout=1)


    async def test_audit_c22_terminal_exception_multi_lane_clean_before_close(self):
        # CR-C22 r9 (AUDIT-C22-9): SUCCESS on 3 lanes without take, then the
        # caller raises; terminal FAILED caller can never take -> ALL lanes
        # clean BEFORE close. Both exception styles covered.
        for style in ('caller_raises', 'next_lane_raises'):
            lanes = [ExecutorLane('unit_r9_te_' + style + str(i), max_workers=1, max_queue=2) for i in range(4)]

            async def caller():
                for l in lanes[:3]:
                    await l.run(lambda: 123)
                if style == 'caller_raises':
                    raise ValueError('uncaught caller failure after success')
                await lanes[3].run(lambda: (_ for _ in ()).throw(ValueError('later lane failure')))

            t = asyncio.create_task(caller())
            result = await asyncio.gather(t, return_exceptions=True)
            await asyncio.sleep(0.05)
            self.assertIsInstance(result[0], ValueError)
            self.assertTrue(t.done())
            self.assertFalse(t.cancelled())
            for l in lanes:
                self.assertEqual(len(l._wait_owner_by_work), 0)
                self.assertEqual(len(l._last_wait_by_caller), 0)
                self.assertEqual(len(l._fc22_armed), 0)
            for l in reversed(lanes):
                await l.close(drain_timeout=1)

    async def test_audit_c22_terminal_success_keeps_until_take(self):
        # CR-C22 r9: a terminal SUCCESS caller (result, no exception, no
        # cancel) still keeps its untaken entry until take (contract).
        lane = ExecutorLane('unit_r9_ts', max_workers=1, max_queue=2)

        async def caller():
            return await lane.run(lambda: 9)

        t = asyncio.create_task(caller())
        result = await t
        await asyncio.sleep(0.05)
        self.assertEqual(result, 9)
        self.assertTrue(t.done())
        self.assertIsNone(t.exception())
        self.assertEqual(len(lane._last_wait_by_caller), 1)
        v = lane.take_queue_wait_ms(t)
        self.assertIsNotNone(v)
        self.assertEqual(len(lane._last_wait_by_caller), 0)
        await lane.close(drain_timeout=1)


if __name__ == "__main__":
    unittest.main()
