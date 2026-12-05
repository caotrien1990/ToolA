"""R1-A addendum: batch-keyed one-shot latch, deterministic fault injection.

WHY this file exists
--------------------
CI #42 (shard 1/4) and the bdb1e0b wedge audit both logged MORE than one
STALLED / FAILED line for a single batch. Two reachable mechanisms produced it:
M1 -- _record_progress clears the active stall/wedge reason in the per-item
finally BEFORE the COMMIT, while _active_batch_since stays set until batch end,
so a commit-tail stall re-latched the same batch; M2 -- the batch was stamped
BEFORE _open_connection, so a slow first connection latched a spurious STALLED
that the first progress record then retracted, letting the hold re-latch.

The fix keys the latch judgement to an internal batch sequence (_batch_seq):
a batch logs STALLED at most once and wedge FAILED at most once; the judged bit
is NOT cleared by progress (which still clears the active reason, preserving
F-A4 admission semantics) and resets ONLY at batch end. These tests inject the
exact stalls deterministically and assert one line per episode -- the pinned
contract, NOT a tolerance of 3. The watchdog is deliberately kept alive across
the injected FINAL tail so a re-latch there would still be counted.

Pre-fix signature (reference probe design_rr_xingchi3_prefx_probe.py):
0.35s tail -> 4 STALLED, 0.25s setup -> 3, F-A4 dropped=1, wedge FAILED=2.
"""
import logging
import threading
import time
from pathlib import Path

from orchestrator.session import store

STORE_LOGGER = store.logger.name
STALLED_PREFIX = "SessionWriter STALLED:"
FAILED_PREFIX = "SessionWriter FAILED:"


def _wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.002)
    return False


class _TailConnection:
    """Wraps the real connection; sleeps inside COMMIT to inject a commit-tail
    stall in the window between the per-item progress record and batch end."""

    def __init__(self, conn, owner):
        self._conn = conn
        self._owner = owner

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def execute(self, sql, *args):
        if sql == "COMMIT":
            self._owner.tail_entered.set()
            time.sleep(self._owner.tail_delay)
        return self._conn.execute(sql, *args)


class _InjectWriter(store.SessionWriter):
    def __init__(self, path, *, setup_delay=0.0, tail_delay=0.0, wedge=False):
        self.setup_delay = setup_delay
        self.tail_delay = tail_delay
        self.tail_entered = threading.Event()
        self._first_open = True
        super().__init__(
            path, batch_window_ms=1, watchdog_interval=0.01,
            stall_seconds=0.1, wedge_multiplier=2 if wedge else 100,
        )

    def _open_connection(self):
        if self._first_open:
            self._first_open = False
            time.sleep(self.setup_delay)
        return _TailConnection(super()._open_connection(), self)


def _count(caplog, prefix):
    return sum(1 for r in caplog.records
               if r.name == STORE_LOGGER and r.getMessage().startswith(prefix))


def _run_episodes(writer, caplog, episodes, *, tail=0.0, main_sleep=0.0, wedge=False):
    """Drive `episodes` held batches; return (entered_episode2, dropped_count)."""
    entered2 = False
    releases = []
    try:
        for episode in range(episodes):
            entered, release = threading.Event(), threading.Event()
            releases.append(release)

            def hold(_conn, entered=entered, release=release):
                entered.set()
                release.wait(5)

            writer.submit("hold", hold, durable=False)
            assert entered.wait(1), f"hold not entered episode {episode + 1}"
            entered2 = entered2 or episode == 1
            assert _wait_until(lambda: writer.failed if wedge else writer.metrics()["stalled"]), \
                "watchdog never judged the held batch"
            time.sleep(0.1 if wedge else 0.2)
            release.set()
            if tail:
                assert writer.tail_entered.wait(1), "commit tail not entered"
                writer.tail_entered.clear()
            assert _wait_until(lambda: not writer.failed if wedge else not writer.metrics()["stalled"]), \
                "verdict not cleared after release"
            time.sleep(main_sleep)
        # Keep the watchdog alive across the injected FINAL tail before close().
        time.sleep(tail + 0.03)
    finally:
        for release in releases:
            release.set()
        writer.close()
    return entered2, writer.metrics()["dropped_count"]


def test_commit_tail_035_logs_one_stalled_per_episode(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger=STORE_LOGGER)
    writer = _InjectWriter(tmp_path / "tail.db", tail_delay=0.35)
    _run_episodes(writer, caplog, 2, tail=0.35)
    assert _count(caplog, STALLED_PREFIX) == 2, "one STALLED per episode, not per latch"


def test_first_setup_025_logs_one_stalled_per_episode(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger=STORE_LOGGER)
    writer = _InjectWriter(tmp_path / "setup.db", setup_delay=0.25)
    _run_episodes(writer, caplog, 2)
    assert _count(caplog, STALLED_PREFIX) == 2, "setup silence is not a stalled batch"


def test_negative_control_005_logs_one_stalled_per_episode(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger=STORE_LOGGER)
    writer = _InjectWriter(tmp_path / "neg.db", tail_delay=0.05)
    _run_episodes(writer, caplog, 2, tail=0.05)
    assert _count(caplog, STALLED_PREFIX) == 2


def test_fa4_drop_branch_does_not_eat_episode_two(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger=STORE_LOGGER)
    writer = _InjectWriter(tmp_path / "fa4.db", tail_delay=0.35)
    entered2, dropped = _run_episodes(writer, caplog, 2, tail=0.35, main_sleep=0.15)
    assert dropped == 0, "episode 2 hold must not be dropped"
    assert entered2, "episode 2 must enter"
    assert _count(caplog, STALLED_PREFIX) == 2


def test_wedge_commit_tail_035_logs_one_failed(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger=STORE_LOGGER)
    writer = _InjectWriter(tmp_path / "wtail.db", tail_delay=0.35, wedge=True)
    _run_episodes(writer, caplog, 1, tail=0.35, main_sleep=0.25, wedge=True)
    assert _count(caplog, FAILED_PREFIX) == 1, "one wedge FAILED per episode"


def test_wedge_first_setup_025_logs_one_failed(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger=STORE_LOGGER)
    writer = _InjectWriter(tmp_path / "wsetup.db", setup_delay=0.25, wedge=True)
    _run_episodes(writer, caplog, 1, wedge=True)
    assert _count(caplog, FAILED_PREFIX) == 1, "one wedge FAILED per episode"


def test_two_batches_sharing_a_timestamp_are_judged_independently(tmp_path, caplog):
    """The judged key MUST be the batch seq, not the batch timestamp.

    Windows monotonic resolution is ~15.6 ms, so two consecutive batches can share
    a stamp. This drives the latch directly with two DISTINCT seqs that carry the
    SAME batch_since (the collision), with the active batch stamp held equal so the
    F25 stale-verdict guard passes. A seq-keyed judged bit sees seq 2 != seq 1 and
    logs batch 2; a timestamp-keyed judged bit would see batch 2's stamp == batch 1's
    (already judged) and wrongly suppress it. Driving the real drain loop cannot force
    the collision deterministically -- freezing the drain clock deadlocks its
    Condition.wait -- so the collision is injected at the latch boundary instead.
    """
    caplog.set_level(logging.WARNING, logger=STORE_LOGGER)
    writer = store.SessionWriter(tmp_path / "collide.db", auto_start=False,
                                 watchdog_interval=0.01, stall_seconds=0.1,
                                 wedge_multiplier=100)
    shared_stamp = time.monotonic() - 1.0  # already older than stall_seconds
    try:
        # Batch 1: seq=1, stamp=shared_stamp. Latch STALLED once.
        with writer._metrics_lock:
            writer._batch_seq = 1
            writer._active_batch_since = shared_stamp
            writer._last_progress_at = shared_stamp
        writer._mark_stalled("episode one", batch_since=shared_stamp, batch_seq=1)
        assert _count(caplog, STALLED_PREFIX) == 1
        # Progress clears the ACTIVE reason but NOT the judged history (that is the
        # fix). Clearing only the reason here -- not calling _clear_stalled, which
        # would also reset the judged bit and let any key pass -- is what makes the
        # shared-timestamp collision discriminate seq from timestamp.
        with writer._metrics_lock:
            writer._stalled_reason = ""
        # Batch 2: seq=2 but the SAME stamp (collision). The judged key must be the
        # seq, so this fresh episode still logs despite the shared timestamp.
        with writer._metrics_lock:
            writer._batch_seq = 2
            writer._active_batch_since = shared_stamp
            writer._last_progress_at = shared_stamp
        writer._mark_stalled("episode two", batch_since=shared_stamp, batch_seq=2)
        assert _count(caplog, STALLED_PREFIX) == 2, \
            "two batches sharing a timestamp must each log STALLED (seq key, not timestamp)"
    finally:
        writer.close()