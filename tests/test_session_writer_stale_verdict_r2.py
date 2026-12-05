"""R2-M1: a watchdog verdict snapshotted on batch N must never latch onto batch
N+1, even when the two batch stamps COLLIDE on the same monotonic value.

R1 keyed the judged history to _batch_seq but the latch itself only compared
timestamps (_verdict_is_stale). Windows monotonic resolution is ~15.6 ms, so two
batches stamped close together share a stamp; the old verdict then passes the
timestamp guard and latches STALLED/FAILED onto the NEW batch (audit M1,
reproduced with REAL monotonic values 4.7-15.3 ms apart). The fix rechecks
batch_seq == self._batch_seq under the metrics lock in BOTH latches.

The replay drives the REAL watchdog: it pauses at the latch entry of its batch-1
verdict; the test ends batch 1, starts and holds batch 2, pins batch 2's stamp
VALUE to batch 1's stamp (forced collision, seq already 2), then resumes the
watchdog holding the seq-1 verdict. Discriminators:
  * the FIRST latch after the resume must be judged on seq 2 (batch 2's own
    verdict), never seq 1 (the stale one);
  * after a mid-batch progress clear + aged progress reset (the audit's
    commit-tail signature), the watchdog must NOT log a second line for the
    same batch -- one STALLED / one wedge FAILED total;
  * a durable submit after batch 2 completes succeeds (no stale-verdict
    contention).
Only the stamp VALUE is substituted -- freezing the clock itself deadlocks
queue.Condition.wait (measured in R1).
"""
import logging
import threading
import time

from orchestrator.session import store

STORE_LOGGER = store.logger.name


def _wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.002)
    return False


def _count(caplog, prefix):
    return sum(1 for r in caplog.records
               if r.name == STORE_LOGGER and r.getMessage().startswith(prefix))


class _ReplayWriter(store.SessionWriter):
    """Real drain + watchdog; the watchdog's first verdict of the chosen kind
    is held at the latch entry until the test resumes it (audit interleaving)."""

    def __init__(self, *args, pause_on="stall", **kwargs):
        self.snapshotted = threading.Event()
        self.resume = threading.Event()
        self._pause_armed = True
        self._pause_on = pause_on
        super().__init__(*args, **kwargs)

    def _mark_stalled(self, reason, **kw):
        if self._pause_on == "stall":
            self._pause_once()
        return super()._mark_stalled(reason, **kw)

    def _mark_failed(self, reason, **kw):
        if kw.get("wedge") and self._pause_on == "wedge":
            self._pause_once()
        return super()._mark_failed(reason, **kw)

    def _pause_once(self):
        if self._pause_armed:
            self._pause_armed = False
            self.snapshotted.set()
            self.resume.wait(timeout=10)


def _run_replay(tmp_path, caplog, *, wedge):
    caplog.set_level(logging.WARNING, logger=STORE_LOGGER)
    writer = _ReplayWriter(tmp_path / "replay.db", batch_window_ms=1,
                           watchdog_interval=0.01, stall_seconds=0.1,
                           wedge_multiplier=2 if wedge else 100,
                           pause_on="wedge" if wedge else "stall")
    release1 = threading.Event()
    entered1 = threading.Event()
    release2 = threading.Event()
    entered2 = threading.Event()

    def hold1(_conn):
        entered1.set()
        release1.wait(10)

    def hold2(_conn):
        entered2.set()
        release2.wait(10)

    try:
        writer.submit("hold1", hold1, durable=False)
        assert entered1.wait(2), "batch 1 never entered"
        assert writer.snapshotted.wait(5), "watchdog never judged batch 1"
        with writer._metrics_lock:
            stamp1 = writer._active_batch_since
            seq1 = writer._batch_seq
        assert seq1 == 1
        # End batch 1 (judged history resets at batch end).
        release1.set()
        assert _wait_until(lambda: writer._active_batch_since == 0.0), "batch 1 never ended"
        # Start batch 2 and hold it.
        writer.submit("hold2", hold2, durable=False)
        assert entered2.wait(2), "batch 2 never entered"
        assert _wait_until(lambda: writer._batch_seq == 2), "batch 2 never stamped"
        # Force the collision: batch 2's stamp VALUE := batch 1's stamp.
        with writer._metrics_lock:
            writer._active_batch_since = stamp1
            writer._last_progress_at = stamp1
        # Resume the watchdog holding the batch-1 (seq 1) verdict.
        writer.resume.set()
        # The stale verdict must be refused; the FIRST latch must be batch 2's
        # OWN verdict (seq 2). Pre-fix the stale seq-1 verdict latches first.
        assert _wait_until(lambda: writer.failed if wedge else writer.metrics()["stalled"]), \
            "no verdict latched after resume"
        with writer._metrics_lock:
            judged = writer._failed_judged_batch if wedge else writer._stalled_judged_batch
        assert judged == 2, f"stale seq-1 verdict latched onto batch 2 (judged={judged})"
        # Audit commit-tail signature: progress clears the active reason but not
        # the judged history; aged progress must NOT produce a second line.
        writer._record_progress()
        with writer._metrics_lock:
            writer._last_progress_at = stamp1
        time.sleep(0.15)  # ~15 watchdog polls inside the same batch
        if wedge:
            assert _count(caplog, "SessionWriter FAILED") == 1, \
                "one wedge FAILED per batch, stale verdict must not add a line"
        else:
            assert _count(caplog, "SessionWriter STALLED") == 1, \
                "one STALLED per batch, stale verdict must not add a line"
        # Finish batch 2; a durable submit afterwards must succeed.
        release2.set()
        assert _wait_until(lambda: not writer.failed and not writer.metrics()["stalled"]), \
            "verdicts not cleared after batch 2 commit"
        result = writer.submit("durable-after", lambda _conn: 7, durable=True, wait_timeout=5)
        assert result == 7
        time.sleep(0.05)
    finally:
        writer.resume.set()
        release1.set()
        release2.set()
        writer.close()
    return writer


def test_stale_watchdog_stall_verdict_does_not_latch_onto_next_batch(tmp_path, caplog):
    _run_replay(tmp_path, caplog, wedge=False)
    assert _count(caplog, "SessionWriter STALLED") == 1, \
        "exactly one STALLED total (batch 2 own); the stale batch-1 verdict must not log"


def test_stale_watchdog_wedge_verdict_does_not_latch_onto_next_batch(tmp_path, caplog):
    _run_replay(tmp_path, caplog, wedge=True)
    assert _count(caplog, "SessionWriter FAILED") == 1, \
        "exactly one wedge FAILED total (batch 2 own); the stale batch-1 verdict must not log"


def test_seq_mismatch_refuses_even_without_timestamp_collision(tmp_path, caplog):
    """Variant: seq differs and timestamps do NOT collide -- the seq guard must
    refuse independently of the timestamp guard. Terminal failure stays unblocked."""
    caplog.set_level(logging.WARNING, logger=STORE_LOGGER)
    writer = store.SessionWriter(tmp_path / "nocollide.db", auto_start=False,
                                 stall_seconds=0.1, wedge_multiplier=2)
    old_stamp = time.monotonic() - 1.0
    try:
        with writer._metrics_lock:
            writer._batch_seq = 2
            writer._active_batch_since = time.monotonic() - 0.5  # different stamp
            writer._last_progress_at = old_stamp
        writer._mark_stalled("STALE", batch_since=old_stamp, batch_seq=1)
        writer._mark_failed("STALE_WEDGE", wedge=True, batch_since=old_stamp, batch_seq=1)
        assert _count(caplog, "SessionWriter STALLED") == 0
        assert _count(caplog, "SessionWriter FAILED") == 0
        assert not writer.metrics()["stalled"] and not writer.failed
        writer._mark_failed("TERMINAL", wedge=False)
        assert writer.failed and not writer._failed_is_wedge
    finally:
        writer.close()