"""Bounded, observable executor lanes for blocking orchestrator work.

Each lane owns its ThreadPoolExecutor so a saturated workload cannot consume the
asyncio default executor used by unrelated request paths.  Capacity includes
running plus queued work; overflow is rejected immediately instead of creating
an unbounded ThreadPoolExecutor queue.
"""
from __future__ import annotations

import asyncio
import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable
from orchestrator.server.fair_admission import FAIR_ADMISSION
from orchestrator import phase_timing as _phase_timing  # Step 0.4: ORCH_PHASE_TIMING

# CR-C22 r7 (AUDIT-C22-6): per-TASK cancel-hook registry shared by ALL lanes.
# One entry per owner task: original cancel method, one wrapper, one
# done-callback, and the set of lanes currently registered for that task.
_FC22_REGISTRY_LOCK = threading.RLock()
_FC22_TASK_HOOKS: dict[Any, dict[str, Any]] = {}


def _fc22_owner_no_consumer(owner: Any) -> bool:
    # CR-C22 r9 (AUDIT-C22-9): True when the owner can NEVER take its wait
    # entry again: cancel-requested (cancelled() or cancelling() > 0) OR
    # terminal with an exception (done() and exception() is not None).
    # A LIVE owner, an uncancel() owner (cancelling() back to 0), and a
    # terminal SUCCESS owner (result, no exception) still have a consumer.
    _cancelled = getattr(owner, 'cancelled', None)
    _cancelling = getattr(owner, 'cancelling', None)
    if (callable(_cancelled) and _cancelled()) or (callable(_cancelling) and _cancelling() > 0):
        return True
    _done = getattr(owner, 'done', None)
    if callable(_done) and _done():
        _exception = getattr(owner, 'exception', None)
        if callable(_exception):
            try:
                return _exception() is not None
            except BaseException:
                # cancelled()/concurrent state race: treat as no consumer
                return True
    return False

class ExecutorLaneError(RuntimeError):
    error_name = "EXECUTOR_LANE_ERROR"
    rejection_reason = "lane_error"

    def __init__(self, lane: str, message: str, status: dict[str, Any]):
        super().__init__(message)
        self.lane = lane
        self.status = status

    def as_payload(self) -> dict[str, Any]:
        overloaded = isinstance(self, ExecutorLaneOverloaded)
        retry_after = max(1, int(float(self.status.get("queue_wait_timeout_seconds", 1)) + 0.999)) if overloaded else None
        return {
            "ok": False,
            "error": str(self),
            "reason": self.rejection_reason,
            "error_name": self.error_name,
            "lane": self.lane,
            "metrics": self.status,
            "executor_lane": self.lane,
            "executor": self.status,
            "retryable": overloaded,
            "retry_after_seconds": retry_after,
            "ca_next_action": (
                "wait_for_retry_after_then_retry_with_backoff; do_not_retry_immediately_or_unchanged"
                if overloaded else "wait_for_orchestrator_restart"
            ),
        }


class ExecutorLaneOverloaded(ExecutorLaneError):
    error_name = "TOOL_OVERLOADED"
    rejection_reason = "lane_full_at_submission"


class ExecutorLaneQueueWaitExceeded(ExecutorLaneOverloaded):
    error_name = "LANE_QUEUE_WAIT_EXCEEDED"
    rejection_reason = "queue_wait_budget_exceeded"


class ExecutorLaneClosed(ExecutorLaneError):
    error_name = "EXECUTOR_SHUTTING_DOWN"
    rejection_reason = "lane_closed"


class ExecutorLane:
    """One bounded ThreadPoolExecutor with thread-safe lifecycle metrics."""

    def __init__(self, name: str, *, max_workers: int, max_queue: int, queue_wait_timeout: float = 5.0):
        if max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        if max_queue < 0:
            raise ValueError("max_queue must be >= 0")
        if queue_wait_timeout <= 0:
            raise ValueError("queue_wait_timeout must be > 0")
        self.name = str(name)
        self.max_workers = int(max_workers)
        self.max_queue = int(max_queue)
        self.capacity = self.max_workers + self.max_queue
        self.queue_wait_timeout = float(queue_wait_timeout)
        self._executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix=f"orch-{self.name}")
        self._lock = threading.RLock()
        self._accepting = True
        self._shutdown_called = False
        self._active = self._queued = self._submitted = self._started = 0
        self._completed = self._failed = self._rejected = 0
        self._cancelled = self._caller_cancelled = self._high_watermark = 0
        self._total_queue_wait_ms = self._max_queue_wait_ms = 0.0
        self._queue_wait_observations = 0
        self._total_service_time_ms = self._max_service_time_ms = 0.0
        self._rejection_counts = {"lane_full_at_submission": 0, "queue_wait_budget_exceeded": 0, "caller_cancelled": 0, "lane_closed": 0}
        self._pending_since: dict[str, float] = {}
        self._active_since: dict[str, float] = {}
        self._futures: dict[str, Future] = {}
        self._work_id_counter = 0  # F-I1: monotonic counter replaces uuid4 for work_id
        # F-C22: per-owner queue-wait attribution (submitting asyncio task -> ms)
        self._wait_owner_by_work: dict[str, Any] = {}
        self._last_wait_by_caller: dict[Any, tuple[Any, float]] = {}
        # CR-C22 r6 (AUDIT-C22-5): armed-cleanup state per owner task
        # (original cancel method, done-callback handle); popped on disarm.
        self._fc22_armed: dict[Any, Any] = {}

    @property
    def accepting(self) -> bool:
        with self._lock:
            return self._accepting

    def _status_locked(self) -> dict[str, Any]:
        now = time.monotonic()
        oldest_wait_ms = max(0.0, (now - min(self._pending_since.values())) * 1000.0) if self._pending_since else 0.0
        oldest_active_age_ms = max(0.0, (now - min(self._active_since.values())) * 1000.0) if self._active_since else 0.0
        return {
            "name": self.name, "max_workers": self.max_workers, "max_queue": self.max_queue,
            "capacity": self.capacity, "queue_wait_timeout_seconds": self.queue_wait_timeout,
            "active": self._active, "queued": self._queued, "in_flight": self._active + self._queued,
            "submitted": self._submitted, "started": self._started, "completed": self._completed,
            "failed": self._failed, "rejected": self._rejected, "rejection_counts": dict(self._rejection_counts),
            "cancelled": self._cancelled, "caller_cancelled": self._caller_cancelled,
            "high_watermark": self._high_watermark, "oldest_wait_ms": round(oldest_wait_ms, 3),
            "oldest_active_age_ms": round(oldest_active_age_ms, 3), "max_queue_wait_ms": round(self._max_queue_wait_ms, 3),
            "avg_queue_wait_ms": round(self._total_queue_wait_ms / self._queue_wait_observations, 3) if self._queue_wait_observations else 0.0,
            "max_service_time_ms": round(self._max_service_time_ms, 3),
            "avg_service_time_ms": round(self._total_service_time_ms / self._completed, 3) if self._completed else 0.0,
            "accepting": self._accepting, "shutdown_called": self._shutdown_called,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._status_locked()

    def take_queue_wait_ms(self, owner: Any) -> float | None:
        """F-C22: measured queue wait for one owner's most recent work item,
        popped. run() captures the submitting asyncio task and takes its own
        entry after the work completes (success OR failure); None when that
        owner had no lane wait. Keyed by task object, never a thread ident.
        CR-C22 r2: entries are (owner, wait_ms) tuples; the owner check keeps
        a stale entry from being read as this call's wait."""
        with self._lock:
            entry = self._last_wait_by_caller.pop(owner, None)
        if entry is None:
            return None
        entry_owner, wait_ms = entry
        # CR-C22 r7: the consumer took the entry; release the kept hook
        # registration so the registry can restore the original cancel.
        self._fc22_disarm_owner_cleanup(owner)
        return wait_ms if entry_owner is owner else None

    def _fc22_drop_terminal_owner(self, owner: Any) -> None:
        # CR-C22 r5/r7/r9: an owner with NO remaining take consumer drops its
        # wait entry by identity: cancel-requested (cancelled() or
        # cancelling()>0) OR terminal FAILED (done() with an exception).
        # A LIVE caller, an uncancel() caller, and a terminal SUCCESS caller
        # keep the entry for take (keep-until-take contracts). Idempotent;
        # metrics untouched.
        if owner is None:
            return
        if _fc22_owner_no_consumer(owner):
            with self._lock:
                self._last_wait_by_caller.pop(owner, None)
        # CR-C22 r7: a terminal task needs no further hooks; release this
        # lane registration (registry restores cancel when fully empty).
        _done = getattr(owner, 'done', None)
        if callable(_done) and _done():
            self._fc22_disarm_owner_cleanup(owner)

    def _fc22_arm_owner_cleanup(self, owner: Any) -> None:
        # CR-C22 r7 (AUDIT-C22-6): cancel-method ownership is per TASK, not
        # per lane. ONE module-level registry entry per owner task holds the
        # original cancel method, ONE wrapper, ONE done-callback, and a set
        # of registered lanes. arm() adds this lane to the set; the wrapper
        # is installed only on the FIRST registration (depth always <= 1).
        # The wrapper drops the wait entry on EVERY registered lane, so a
        # post-SUCCESS external cancel (AUDIT-C22-7) still cleans the entry
        # of a lane whose run() already returned.
        if owner is None:
            return
        with _FC22_REGISTRY_LOCK:
            state = _FC22_TASK_HOOKS.get(owner)
            if state is None:
                _orig = getattr(owner, 'cancel', None)
                _orig = _orig if callable(_orig) else None
                state = {'orig': _orig, 'wrapper': None, 'cb': None, 'lanes': set()}
                _FC22_TASK_HOOKS[owner] = state
            state['lanes'].add(self)
            if state['wrapper'] is None and state['orig'] is not None:
                _orig_cancel = state['orig']
                def _fc22_cancel(*a: Any, **k: Any) -> Any:
                    with _FC22_REGISTRY_LOCK:
                        _lanes = tuple(_FC22_TASK_HOOKS.get(owner, {}).get('lanes', ()))
                    for _l in _lanes:
                        _l._fc22_drop_terminal_owner(owner)
                    return _orig_cancel(*a, **k)
                try:
                    owner.cancel = _fc22_cancel  # type: ignore[method-assign]
                    state['wrapper'] = _fc22_cancel
                except (AttributeError, TypeError):
                    state['orig'] = None
            if state['cb'] is None:
                _adc = getattr(owner, 'add_done_callback', None)
                if callable(_adc):
                    def _fc22_done_cb(_t: Any, o: Any = owner) -> None:
                        with _FC22_REGISTRY_LOCK:
                            _lanes = tuple(_FC22_TASK_HOOKS.get(o, {}).get('lanes', ()))
                        for _l in _lanes:
                            _l._fc22_drop_terminal_owner(o)
                    _adc(_fc22_done_cb)
                    state['cb'] = _fc22_done_cb
        with self._lock:
            self._fc22_armed[owner] = True

    def _fc22_disarm_owner_cleanup(self, owner: Any) -> None:
        # CR-C22 r7/r8 (AUDIT-C22-6/8): remove THIS lane's ACTIVE registration
        # only. A lane with an UNTAKEN wait entry stays in the registry lane
        # set (regardless of other lanes) so the shared cancel wrapper and
        # done-callback iterate EVERY lane that still holds an entry of this
        # task -- multi-lane untaken SUCCESS + external cancel cleans ALL of
        # them BEFORE close. The entry leaves the set only via take or drop.
        # When the set empties, restore the ORIGINAL cancel method (guarded)
        # and remove the done-callback; no orphan wrapper, any disarm order.
        if owner is None:
            return
        with self._lock:
            self._fc22_armed.pop(owner, None)
            _has_entry = owner in self._last_wait_by_caller
        # CR-C22 r9: drop ONLY for a terminal owner with no take consumer.
        # A LIVE cancel-requested owner (caught-cancel / uncancel path) keeps
        # the entry here; the cancel-wrapper/done-callback drop route handles
        # it at cancel request / terminal state (r8 caught-uncancel contract).
        _fc22_done_fn = getattr(owner, 'done', None)
        _fc22_terminal = callable(_fc22_done_fn) and _fc22_done_fn()
        with _FC22_REGISTRY_LOCK:
            state = _FC22_TASK_HOOKS.get(owner)
            if state is None:
                return
            if _has_entry and not (_fc22_terminal and _fc22_owner_no_consumer(owner)):
                # keep this lane registered until the entry is taken/dropped
                state['lanes'].add(self)
                with self._lock:
                    self._fc22_armed[owner] = True
                return
            if _has_entry:
                with self._lock:
                    self._last_wait_by_caller.pop(owner, None)
            state['lanes'].discard(self)
            if state['lanes']:
                return
            _FC22_TASK_HOOKS.pop(owner, None)
        _orig = state['orig']
        if state['wrapper'] is not None and _orig is not None:
            try:
                if getattr(owner, 'cancel', None) is state['wrapper']:
                    owner.cancel = _orig  # type: ignore[method-assign]
            except (AttributeError, TypeError):
                pass
        _remove = getattr(owner, 'remove_done_callback', None)
        if state['cb'] is not None and callable(_remove):
            try:
                _remove(state['cb'])
            except (ValueError, RuntimeError):
                pass

    def _invoke(self, work_id: str, submitted_at: float, func: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        started_at = time.monotonic()
        with self._lock:
            if work_id not in self._pending_since:
                raise ExecutorLaneQueueWaitExceeded(self.name, f"executor lane '{self.name}' queue wait budget expired", self._status_locked())
            self._pending_since.pop(work_id, None)
            self._active_since[work_id] = started_at
            self._queued = max(0, self._queued - 1)
            self._active += 1
            self._started += 1
            wait_ms = max(0.0, (started_at - submitted_at) * 1000.0)
            self._total_queue_wait_ms += wait_ms
            self._queue_wait_observations += 1
            self._max_queue_wait_ms = max(self._max_queue_wait_ms, wait_ms)
            # F-C22: per-item attribution for the events.queue_wait_ms column.
            # Owner = the submitting asyncio task (recorded in _submit); the
            # worker thread fills the measured value here under the same lock.
            # CR-C22 r2: store (owner, wait) so take can verify the entry belongs
            # to THIS work item, never a later submission's wait.
            _fc22_owner = self._wait_owner_by_work.pop(work_id, None)
            if _fc22_owner is not None:
                self._last_wait_by_caller[_fc22_owner] = (_fc22_owner, wait_ms)
        failed = False
        try:
            return func(*args, **kwargs)
        except BaseException:
            failed = True
            raise
        finally:
            finished_at = time.monotonic()
            with self._lock:
                self._active_since.pop(work_id, None)
                self._active = max(0, self._active - 1)
                self._completed += 1
                service_ms = max(0.0, (finished_at - started_at) * 1000.0)
                self._total_service_time_ms += service_ms
                self._max_service_time_ms = max(self._max_service_time_ms, service_ms)
                if failed:
                    self._failed += 1
                    # CR-C22 r3 (AUDIT-C22-3): a failed work item will never be
                    # taken by the wrapper (it raises), and a direct lane.run()
                    # caller never takes at all. Drop the owner entry here so a
                    # completed/failed Task is not retained. Success keeps it for
                    # the wrapper take (attribution).
                    if _fc22_owner is not None:
                        self._last_wait_by_caller.pop(_fc22_owner, None)
                elif _fc22_owner is not None:
                    # CR-C22 r4 (AUDIT-C22-4): cancel-after-start. The owner was
                    # popped from _wait_owner_by_work above, so run() finally has
                    # no owner to clean; a direct caller has no wrapper cleanup.
                    # If the owner task is ALREADY done (cancelled or finished)
                    # nobody will take its wait entry -> drop it here by identity.
                    # A live wrapper owner is not done, so its entry stays for the
                    # wrapper take (attribution preserved).
                    _fc22_done = getattr(_fc22_owner, 'done', None)
                    if callable(_fc22_done) and _fc22_done():
                        self._last_wait_by_caller.pop(_fc22_owner, None)

    def _future_done(self, work_id: str, future: Future) -> None:
        with self._lock:
            self._futures.pop(work_id, None)
            if future.cancelled() and work_id in self._pending_since:
                self._pending_since.pop(work_id, None)
                self._queued = max(0, self._queued - 1)
                self._completed += 1
                self._cancelled += 1
                # CR-C22 r3 (AUDIT-C22-3): cancelled before the executor started
                # -> _invoke never ran, so the owner registration is still here.
                # Drop it (and any stale wait entry) on the worker side too; the
                # run() finally covers the caller side. Idempotent pops.
                _fc22_owner = self._wait_owner_by_work.pop(work_id, None)
                if _fc22_owner is not None:
                    self._last_wait_by_caller.pop(_fc22_owner, None)

    def _expire_queued(self, work_id: str, future: Future) -> ExecutorLaneQueueWaitExceeded | None:
        with self._lock:
            if work_id not in self._pending_since:
                return None
            wait_ms = max(0.0, (time.monotonic() - self._pending_since[work_id]) * 1000.0)
            self._total_queue_wait_ms += wait_ms
            self._queue_wait_observations += 1
            self._max_queue_wait_ms = max(self._max_queue_wait_ms, wait_ms)
            self._rejected += 1
            self._rejection_counts["queue_wait_budget_exceeded"] += 1
            self._pending_since.pop(work_id, None)
            self._wait_owner_by_work.pop(work_id, None)  # F-C22: expired work never runs
            self._queued = max(0, self._queued - 1)
            error = ExecutorLaneQueueWaitExceeded(self.name, f"executor lane '{self.name}' did not start within {self.queue_wait_timeout:.3f}s queue wait budget", self._status_locked())
        future.cancel()
        return error

    def _submit(self, func: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any], owner: Any = None) -> tuple[Future, str]:
        submitted_at = time.monotonic()
        # F-I1: monotonic counter instead of uuid4 (process-local, no syscall)
        with self._lock:
            work_id = f"w{self._work_id_counter}"
            self._work_id_counter += 1
            if not self._accepting:
                self._rejected += 1
                self._rejection_counts["lane_closed"] += 1
                raise ExecutorLaneClosed(self.name, f"executor lane '{self.name}' is shutting down", self._status_locked())
            if self._active + self._queued >= self.capacity:
                self._rejected += 1
                self._rejection_counts["lane_full_at_submission"] += 1
                raise ExecutorLaneOverloaded(self.name, f"executor lane '{self.name}' capacity {self.capacity} is full", self._status_locked())
            self._queued += 1
            self._submitted += 1
            self._pending_since[work_id] = submitted_at
            # F-C22: attribute the measured wait to the submitting task.
            self._wait_owner_by_work[work_id] = owner
            self._high_watermark = max(self._high_watermark, self._active + self._queued)
            try:
                future = self._executor.submit(self._invoke, work_id, submitted_at, func, args, kwargs)
            except BaseException:
                self._queued = max(0, self._queued - 1)
                self._submitted = max(0, self._submitted - 1)
                self._pending_since.pop(work_id, None)
                self._wait_owner_by_work.pop(work_id, None)  # F-C22
                raise
            self._futures[work_id] = future
            future.add_done_callback(lambda done, wid=work_id: self._future_done(wid, done))
            return future, work_id

    async def run(self, func: Callable[..., Any], /, *args: Any, queue_wait_deadline: float | None = None,
                  completion_callback=None, **kwargs: Any) -> Any:
        # F-C22: capture the OWNER task here (run() executes in the caller's
        # task); _submit may be called from other contexts where current_task
        # is None, so the owner is passed explicitly.
        _fc22_owner = asyncio.current_task()
        future, work_id = self._submit(func, args, kwargs, owner=_fc22_owner)
        # CR-C22 r5: arm terminal-state cleanup on the caller task itself
        # (done-callback + first-cancel hook). The done-callback is the
        # load-bearing route for a caught-cancel caller that finishes after
        # the worker; the cancel hook drops the entry at the first cancel
        # request (defense in depth, also covers a caller that never finishes).
        self._fc22_arm_owner_cleanup(_fc22_owner)
        if completion_callback is not None:
            future.add_done_callback(completion_callback)
        wrapped = asyncio.wrap_future(future)
        deadline_at = queue_wait_deadline or (time.monotonic() + self.queue_wait_timeout)
        deadline = asyncio.create_task(asyncio.sleep(max(0.0, deadline_at - time.monotonic())))
        try:
            done, _ = await asyncio.wait({wrapped, deadline}, return_when=asyncio.FIRST_COMPLETED)
            if wrapped in done:
                return await wrapped
            error = self._expire_queued(work_id, future)
            if error is not None:
                raise error
            return await wrapped
        except asyncio.CancelledError:
            current_task = asyncio.current_task()
            with self._lock:
                shutdown_cancelled = (self._shutdown_called and future.cancelled()
                                      and (current_task is None or current_task.cancelling() == 0))
                if shutdown_cancelled:
                    error = ExecutorLaneClosed(self.name,
                        f"executor lane '{self.name}' cancelled queued work during shutdown", self._status_locked())
                else:
                    self._caller_cancelled += 1
                    self._rejection_counts["caller_cancelled"] += 1
                    error = None
            if error is not None:
                raise error from None
            future.cancel()
            raise
        finally:
            deadline.cancel()
            # CR-C22 r3 (AUDIT-C22-3): a work item that never ran (cancelled
            # before start / expired) leaves its owner in _wait_owner_by_work;
            # _invoke never popped it. Drop it here so no completed/cancelled
            # Task stays strongly referenced. A work item that DID run had its
            # owner popped by _invoke, so this is a no-op on the success path
            # and the wrapper can still take the measured wait (attribution).
            with self._lock:
                _fc22_owner_run = self._wait_owner_by_work.pop(work_id, None)
                if _fc22_owner_run is not None:
                    self._last_wait_by_caller.pop(_fc22_owner_run, None)
            # CR-C22 r7 (AUDIT-C22-6/7): the per-task hook registry owns the
            # cancel wrapper; disarm only removes THIS lane's registration.
            # The wrapper persists while ANY lane holds an entry or an
            # untaken wait entry exists (post-SUCCESS external cancel must
            # still drop it). No per-lane cancel snapshot/restore. Runs AFTER
            # the never-ran cleanup so an exception path leaves no entry.
            self._fc22_disarm_owner_cleanup(_fc22_owner)
    def submit(self, func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future:
        """Submit work while preserving bounded admission and lane metrics."""
        future, _ = self._submit(func, args, kwargs)
        return future

    async def close(self, *, drain_timeout: float = 10.0) -> dict[str, Any]:
        with self._lock:
            self._accepting = False
        deadline = time.monotonic() + max(0.0, float(drain_timeout))
        while True:
            with self._lock:
                drained = self._active == 0 and self._queued == 0
            if drained or time.monotonic() >= deadline:
                break
            await asyncio.sleep(0.01)

        with self._lock:
            if not self._shutdown_called:
                self._shutdown_called = True
                shutdown_now = True
            else:
                shutdown_now = False
        if shutdown_now:
            self._executor.shutdown(wait=drained, cancel_futures=not drained)
        # CR-C22 r3 (AUDIT-C22-3): after drain/close no work item can still be
        # taken, so any residual owner/wait registration is a leak (e.g. a
        # direct lane.run() success owner nobody took, or a cancel raced past
        # the per-call cleanup). Sweep both maps; metrics are untouched.
        with self._lock:
            self._wait_owner_by_work.clear()
            self._last_wait_by_caller.clear()
            # CR-C22 r6: backstop disarm for owners whose run() kept the
            # hooks (cancel-requested) and never reached terminal state.
            for _fc22_o in list(self._fc22_armed):
                self._fc22_disarm_owner_cleanup(_fc22_o)
        result = self.status()
        result["drained"] = drained
        result["drain_timeout_seconds"] = max(0.0, float(drain_timeout))
        return result


_LANE_DEFAULTS: dict[str, tuple[int, int]] = {
    "read_io": (12, 48), "search": (8, 24), "command": (4, 16), "test": (2, 6),
    "git": (4, 16), "backup": (1, 2), "council_provider": (8, 32),
}
_LANE_QUEUE_WAIT_DEFAULTS = {
    "read_io": 2.0, "search": 2.0, "command": 5.0, "test": 10.0,
    "git": 5.0, "backup": 5.0, "council_provider": 10.0,
}
_QUEUE_WAIT_MIN_SECONDS = 0.05
_QUEUE_WAIT_MAX_SECONDS = 60.0
_LANES: dict[str, ExecutorLane] = {}
_LANES_LOCK = threading.RLock()
_LANES_CLOSING = False


def _lane_config(name: str) -> tuple[int, int, float]:
    default_workers, default_queue = _LANE_DEFAULTS[name]
    env_name = name.upper()
    workers = max(1, int(os.environ.get(f"ORCH_EXEC_{env_name}_WORKERS", default_workers)))
    queue_size = max(0, int(os.environ.get(f"ORCH_EXEC_{env_name}_QUEUE", default_queue)))
    raw_wait = float(os.environ.get(f"ORCH_EXEC_{env_name}_QUEUE_WAIT_SECONDS", _LANE_QUEUE_WAIT_DEFAULTS[name]))
    queue_wait_timeout = min(_QUEUE_WAIT_MAX_SECONDS, max(_QUEUE_WAIT_MIN_SECONDS, raw_wait))
    return workers, queue_size, queue_wait_timeout


def _idle_lane_status(name: str, *, registry_closing: bool) -> dict[str, Any]:
    """Describe an uncreated lane without allocating a ThreadPoolExecutor."""
    workers, queue_size, queue_wait_timeout = _lane_config(name)
    return {
        "name": name, "max_workers": workers, "max_queue": queue_size,
        "capacity": workers + queue_size, "queue_wait_timeout_seconds": queue_wait_timeout,
        "active": 0, "queued": 0, "in_flight": 0, "submitted": 0, "started": 0,
        "completed": 0, "failed": 0, "rejected": 0,
        "rejection_counts": {"lane_full_at_submission": 0, "queue_wait_budget_exceeded": 0, "caller_cancelled": 0, "lane_closed": 0},
        "cancelled": 0, "caller_cancelled": 0, "high_watermark": 0,
        "oldest_wait_ms": 0.0, "oldest_active_age_ms": 0.0,
        "max_queue_wait_ms": 0.0, "avg_queue_wait_ms": 0.0,
        "max_service_time_ms": 0.0, "avg_service_time_ms": 0.0,
        "accepting": not registry_closing, "shutdown_called": False,
        "registry_closing": registry_closing,
    }


def _registry_lane_status(
    name: str,
    lane: ExecutorLane | None,
    *,
    registry_closing: bool,
) -> dict[str, Any]:
    row = lane.status() if lane is not None else _idle_lane_status(
        name,
        registry_closing=registry_closing,
    )
    row["registry_closing"] = registry_closing
    return row


def _registry_closed_error(name: str) -> ExecutorLaneClosed:
    lane = _LANES.get(name)
    status = _registry_lane_status(name, lane, registry_closing=True)
    return ExecutorLaneClosed(
        name,
        f"executor lane registry is shutting down; lane '{name}' is closed",
        status,
    )


def get_executor_lane(name: str) -> ExecutorLane:
    if name not in _LANE_DEFAULTS:
        raise KeyError(f"unknown executor lane: {name}")
    with _LANES_LOCK:
        if _LANES_CLOSING:
            raise _registry_closed_error(name)
        lane = _LANES.get(name)
        if lane is None or not lane.accepting:
            workers, queue_size, queue_wait_timeout = _lane_config(name)
            lane = ExecutorLane(name, max_workers=workers, max_queue=queue_size, queue_wait_timeout=queue_wait_timeout)
            _LANES[name] = lane
        return lane


async def run_in_executor_lane(
    name: str,
    func: Callable[..., Any],
    /,
    *args: Any,
    **kwargs: Any,
) -> Any:
    lane = get_executor_lane(name)
    _fc22_owner = asyncio.current_task()  # F-C22: unique per concurrent call
    deadline = time.monotonic() + lane.queue_wait_timeout
    permit = await FAIR_ADMISSION.acquire(name, deadline=deadline)
    # Step 0.4: fair admission passed. The recorder (if any) rides a ContextVar
    # set by the dispatcher; a lane worker thread does NOT inherit it via
    # ThreadPoolExecutor, so capture it here and set it explicitly inside the
    # wrapper -- that is also where `lane_started` (true worker start) lands.
    from orchestrator import lock_holder_trace as _holder_trace
    _holder_tool = _holder_trace.current_tool() if _holder_trace.enabled() else None
    _pt = _phase_timing.current()
    _phase_timing.mark(_pt, "fair_admitted")
    from orchestrator.session import store as _store
    _store_deadline = time.monotonic() + _store._SESSION_CALL_WAIT_SECONDS

    def _pt_run(*_a: Any, **_k: Any) -> Any:
        _holder_tok = _holder_trace.set_current_tool(_holder_tool)
        _pt_tok = _phase_timing.set_current(_pt)
        _store_tok = _store._SESSION_CALL_DEADLINE.set(_store_deadline)
        _wait_tok = _store._SESSION_WAIT_OBSERVER.set(permit.set_wait_cause)
        try:
            _phase_timing.mark(_pt, "lane_started")
            return func(*_a, **_k)
        finally:
            _store._SESSION_WAIT_OBSERVER.reset(_wait_tok)
            _store._SESSION_CALL_DEADLINE.reset(_store_tok)
            _phase_timing.reset_current(_pt_tok)
            _holder_trace.reset_current_tool(_holder_tok)
    try:
        _fc22_result = await lane.run(_pt_run, *args, queue_wait_deadline=deadline,
                                      completion_callback=lambda _done: permit.release(), **kwargs)
        # F-C22: take THIS call's measured lane queue wait (owner-keyed, popped).
        _fc22_wait = lane.take_queue_wait_ms(_fc22_owner)
        # F-C22: the executor lane MEASURES its queue wait but only aggregated it
        # into lane stats; the per-event events.queue_wait_ms column stayed NULL
        # on this path. Stamp the measured wait onto a dict payload so the
        # dispatcher envelope -> _compact_accounting_result -> store persists it.
        # setdefault: a tool that already reports its own queue_wait_ms wins.
        # >0 only: an unqueued call keeps its old payload shape (no new key).
        if isinstance(_fc22_result, dict) and _fc22_wait is not None and _fc22_wait > 0:
            _fc22_result.setdefault("queue_wait_ms", int(round(_fc22_wait)))
        return _fc22_result
    except BaseException:
        # No Future means no completion callback. Idempotence covers all races.
        permit.release()
        # CR-C22 r2: a failed/cancelled call must not leave its owner task
        # retained in _last_wait_by_caller (take only ran on success before).
        lane.take_queue_wait_ms(_fc22_owner)
        raise


def executor_lane_status() -> list[dict[str, Any]]:
    with _LANES_LOCK:
        lanes = {name: _LANES.get(name) for name in _LANE_DEFAULTS}
        registry_closing = _LANES_CLOSING
    rows = [_registry_lane_status(name, lanes[name], registry_closing=registry_closing)
            for name in _LANE_DEFAULTS]
    fair = FAIR_ADMISSION.status()
    for row in rows:
        row["fair_admission"] = fair
    return rows


async def shutdown_executor_lanes(*, drain_timeout: float = 10.0) -> list[dict[str, Any]]:
    global _LANES_CLOSING
    with _LANES_LOCK:
        _LANES_CLOSING = True
        FAIR_ADMISSION.close()
        lanes = list(_LANES.values())
    if not lanes:
        return []
    results = await asyncio.gather(
        *(lane.close(drain_timeout=drain_timeout) for lane in lanes),
        return_exceptions=True,
    )
    rows: list[dict[str, Any]] = []
    for lane, result in zip(lanes, results, strict=True):
        if isinstance(result, BaseException):
            row = lane.status()
            row.update({"drained": False, "shutdown_error": str(result)})
            rows.append(row)
        else:
            rows.append(result)
    return rows


def _reset_executor_lanes_for_tests() -> None:
    """Explicit test-only reset; never discard a live or unclosed executor."""
    global _LANES_CLOSING
    with _LANES_LOCK:
        unsafe = []
        for name, lane in _LANES.items():
            status = lane.status()
            if status["accepting"] or status["in_flight"] or not status["shutdown_called"]:
                unsafe.append(name)
        if unsafe:
            raise RuntimeError(
                "cannot reset executor lane registry before shutdown drains: "
                + ", ".join(sorted(unsafe)),
            )
        _LANES.clear()
        _LANES_CLOSING = False
        FAIR_ADMISSION.reset_for_tests()
