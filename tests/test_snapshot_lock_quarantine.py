"""SNAPSHOT-LOCK quarantine (TOOLA 2026-11-29).

WHY: one UNREADABLE source file (writer-held lock / transient ACL) used to
abort the WHOLE snapshot publish -- capture_stable_file raised
SnapshotCaptureChanged and neither publish loop isolated it, so search_code
returned null for the entire project (measured: 9 SNAPSHOT_CAPTURE_RACE on
librarian.db.writer.lock while 588 searches succeeded). The fix quarantines
ONLY the unreadable file via the existing snapshot_omitted_files mechanism,
keeps every readable file searchable, and surfaces the omission in the
manifest identity AND the search_code result.

Pinned invariants these tests encode (spec TOOLA_SNAPSHOT_LOCK_FIX_SPEC_20261129):
- a file CHANGING during capture STILL aborts the publish (mode "changing");
- the unreadable mode is quarantined on a FRESH capture -- the deny is active
  while the bytes are read and the stat differs from any prior record, because
  a released lock proves nothing (the reuse path would skip the capture);
- write path (index supplied): the omission reaches the INDEX side BEFORE
  _validate_index_against_records, so no "INDEX/manifest file set mismatch";
- disappeared sources are skipped, not fatal;
- a later successful capture clears the omission (self-heal);
- SnapshotDeadlineExceeded / SnapshotIntegrityError still propagate.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import surgical_mapper as sm
from orchestrator import search_snapshots as snapshots
from orchestrator.server import executor_lanes
from orchestrator.tools import search as search_module


def _reset_lane_suite() -> None:
    asyncio.run(executor_lanes.shutdown_executor_lanes(drain_timeout=0))
    executor_lanes._reset_executor_lanes_for_tests()


def setUpModule() -> None:
    _reset_lane_suite()


def tearDownModule() -> None:
    _reset_lane_suite()

class _QuarantineBase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="snapshot_lock_quarantine_")).resolve()
        # write_bytes (not write_text): Windows text mode would translate the
        # newline to CRLF and the blob-byte assertions below would compare
        # against the wrong bytes. The snapshot captures raw disk bytes.
        (self.root / "a.py").write_bytes(b"ALPHA_TOKEN = 1\n")
        (self.root / "b.py").write_bytes(b"BETA_TOKEN = 2\n")
        # The incident shape: a root-level writer lock, gate-supported (.lock),
        # content b"0" -- exactly the ToolQ librarian.db.writer.lock case.
        (self.root / "held.lock").write_bytes(b"0")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def _publish(self, **kwargs) -> str:
        params = dict(
            include_file=lambda path: path.suffix in {".py", ".lock"},
            skip_dir=lambda name: name.startswith("."),
            index=None,
        )
        params.update(kwargs)
        return snapshots.publish_snapshot(self.root, **params)

    def _index(self, relatives=("a.py", "b.py", "held.lock")) -> dict:
        files = {}
        for relative in relatives:
            path = self.root / relative
            payload = path.read_bytes()
            stat_result = path.stat()
            files[relative] = {
                "hash": hashlib.md5(payload).hexdigest(),
                "size_bytes": len(payload),
                "mtime": stat_result.st_mtime,
                "group": "source",
            }
        return {"schema_version": 2, "files": files}

    def _deny_held_lock_reads(self, counter: list):
        """Deny _read_file_bytes ONLY for held.lock, counting every denied call.

        The counter is the fresh-capture proof: if the reuse path skipped the
        capture the counter stays 0 and the test must fail -- a released lock
        (or an unchanged-stat reuse) proves nothing about the fix.
        """
        original_read = snapshots._read_file_bytes
        target = (self.root / "held.lock").resolve()

        def denied_read(path, watchdog=None):
            if Path(path).resolve() == target:
                counter.append(1)
                raise PermissionError(13, "Permission denied", str(path))
            return original_read(path, watchdog)

        return mock.patch.object(snapshots, "_read_file_bytes", side_effect=denied_read)

    def _manifest(self, snapshot_id: str) -> dict:
        with snapshots.pin_current_snapshot(self.root) as pin:
            self.assertEqual(pin.snapshot_id, snapshot_id)
            return dict(pin.manifest)

class TestUnreadableQuarantine(_QuarantineBase):
    def test_unreadable_fresh_capture_quarantines_and_publish_succeeds(self) -> None:
        # FRESH capture: no prior snapshot exists, so no record can be reused;
        # the deny is active during the actual byte read (counter asserted).
        denied: list = []
        with self._deny_held_lock_reads(denied):
            snapshot_id = self._publish()
        self.assertGreaterEqual(len(denied), 1, "capture was reused, not fresh -- vacuous test")
        manifest = self._manifest(snapshot_id)
        paths = {record["path"] for record in manifest["files"]}
        self.assertEqual(paths, {"a.py", "b.py"})
        omitted = manifest.get("snapshot_omitted_files")
        self.assertIsInstance(omitted, dict)
        self.assertIn("held.lock", omitted)
        self.assertIn("Permission denied", omitted["held.lock"])
        # Readable files stay fully searchable in the published generation.
        with snapshots.pin_current_snapshot(self.root) as pin:
            self.assertEqual(pin.read_bytes("a.py"), b"ALPHA_TOKEN = 1\n")
            self.assertEqual(pin.read_bytes("b.py"), b"BETA_TOKEN = 2\n")
            with self.assertRaises(FileNotFoundError):
                pin.read_bytes("held.lock")

    def test_write_path_index_receives_omission_no_set_mismatch(self) -> None:
        # The lock file IS in the INDEX (the incident state). A bare skip would
        # fail _validate_index_against_records with "INDEX/manifest file set
        # mismatch"; the quarantine must reach the INDEX side instead.
        index = self._index()
        self.assertIn("held.lock", index["files"])
        denied: list = []
        with self._deny_held_lock_reads(denied):
            snapshot_id = self._publish(index=index)
        self.assertGreaterEqual(len(denied), 1)
        self.assertNotIn("held.lock", index["files"])
        self.assertIn("held.lock", index.get("snapshot_omitted_files", {}))
        manifest = self._manifest(snapshot_id)
        self.assertTrue(manifest["index_authoritative"])
        self.assertEqual(
            {record["path"] for record in manifest["files"]},
            set(index["files"]),
        )
        with snapshots.pin_current_snapshot(self.root) as pin:
            published_index = pin.read_index()
        self.assertNotIn("held.lock", published_index["files"])
        self.assertIn("held.lock", published_index["snapshot_omitted_files"])

    def test_incremental_fast_path_quarantines_unreadable_changed_file(self) -> None:
        first = self._publish(index=self._index())
        self.assertIsNotNone(first)
        # Stat change (size 1 -> 2) forces a FRESH capture on the fast path:
        # the prior record can no longer be reused.
        (self.root / "held.lock").write_bytes(b"01")
        index = self._index()
        denied: list = []
        with self._deny_held_lock_reads(denied):
            second = self._publish(index=index, changed_paths={"held.lock": "modified"})
        self.assertGreaterEqual(len(denied), 1)
        self.assertNotEqual(second, first)
        manifest = self._manifest(second)
        self.assertEqual(
            {record["path"] for record in manifest["files"]},
            {"a.py", "b.py"},
        )
        self.assertIn("held.lock", manifest.get("snapshot_omitted_files", {}))
        self.assertNotIn("held.lock", index["files"])
        self.assertIn("held.lock", index.get("snapshot_omitted_files", {}))

    def test_changing_during_capture_still_aborts_with_index_supplied(self) -> None:
        # Mode (a) on the WRITE path: the pinned abort must hold even when an
        # index is supplied -- quarantine is ONLY for the unreadable mode.
        target = self.root / "a.py"
        original_read = snapshots._read_file_bytes
        mutation_count = 0

        def changing_read(path, watchdog=None):
            nonlocal mutation_count
            payload = original_read(path, watchdog)
            if Path(path).resolve() == target.resolve():
                mutation_count += 1
                target.write_bytes(payload + (b"x" * mutation_count))
            return payload

        with mock.patch.object(snapshots, "_read_file_bytes", side_effect=changing_read):
            with self.assertRaises(snapshots.SnapshotCaptureChanged) as caught:
                self._publish(index=self._index())
        self.assertEqual(getattr(caught.exception, "capture_mode", None), "changing")
        self.assertIsNone(snapshots.current_snapshot_id(self.root))

    def test_disappeared_file_is_skipped_not_fatal(self) -> None:
        # The file passes the walk gate, then vanishes BEFORE the capture's
        # strict resolve (:316, mode "disappeared"): include_file admits it and
        # unlinks it, so capture_stable_file's resolve(strict=True) raises. The
        # omission reason must be the :316 text, proving that branch ran.
        target = (self.root / "held.lock").resolve()
        unlinked: list = []

        def include_then_vanish(path):
            if path.suffix not in {".py", ".lock"}:
                return False
            if Path(path).resolve() == target:
                unlinked.append(1)
                target.unlink()
            return True

        snapshot_id = self._publish(include_file=include_then_vanish)
        self.assertEqual(len(unlinked), 1)
        manifest = self._manifest(snapshot_id)
        self.assertEqual(
            {record["path"] for record in manifest["files"]},
            {"a.py", "b.py"},
        )
        omitted = manifest.get("snapshot_omitted_files", {})
        self.assertIn("held.lock", omitted)
        self.assertIn("source disappeared before capture", omitted["held.lock"])

    def test_later_successful_capture_clears_omission(self) -> None:
        index = self._index()
        denied: list = []
        with self._deny_held_lock_reads(denied):
            first = self._publish(index=index)
        self.assertIn("held.lock", index.get("snapshot_omitted_files", {}))
        # The writer releases the lock and the INDEX side recovers the file via
        # the EXISTING patch mechanism (a successful capture clears the omission).
        (self.root / "held.lock").write_bytes(b"012")
        payload = (self.root / "held.lock").read_bytes()
        stat_result = (self.root / "held.lock").stat()
        sm._index_apply_patch(index, {
            "file": "held.lock",
            "hash": hashlib.md5(payload).hexdigest(),
            "size_bytes": len(payload),
            "mtime": stat_result.st_mtime,
            "group": "source",
        }, False)
        self.assertNotIn("snapshot_omitted_files", index)
        second = self._publish(index=index)
        self.assertNotEqual(second, first)
        manifest = self._manifest(second)
        self.assertEqual(
            {record["path"] for record in manifest["files"]},
            {"a.py", "b.py", "held.lock"},
        )
        self.assertNotIn("snapshot_omitted_files", manifest)

    def test_deadline_still_propagates_not_quarantined(self) -> None:
        with self.assertRaises(snapshots.SnapshotDeadlineExceeded):
            self._publish(deadline_at=time.monotonic() - 1.0)
        self.assertIsNone(snapshots.current_snapshot_id(self.root))

    def test_integrity_error_still_propagates_not_quarantined(self) -> None:
        original = snapshots.capture_stable_file

        def integrity_probe(root, file_path, **kwargs):
            if Path(file_path).name == "held.lock":
                raise snapshots.SnapshotIntegrityError("probe: integrity failures are never quarantined")
            return original(root, file_path, **kwargs)

        with mock.patch.object(snapshots, "capture_stable_file", side_effect=integrity_probe):
            with self.assertRaises(snapshots.SnapshotIntegrityError):
                self._publish()
        self.assertIsNone(snapshots.current_snapshot_id(self.root))

class TestSearchPathSurfacing(_QuarantineBase):
    def test_search_code_result_names_the_omitted_file(self) -> None:
        # End-to-end on the SEARCH path: no CURRENT yet, the held lock denies a
        # FRESH capture during the search's own publish; the search must succeed
        # over the readable files AND name the omission in its result.
        denied: list = []
        with self._deny_held_lock_reads(denied):
            raw = asyncio.run(search_module.search_code(
                query="ALPHA_TOKEN", path=str(self.root),
                project_path=str(self.root), mode="text"))
        payload = json.loads(raw)
        self.assertTrue(payload.get("ok"), payload)
        self.assertGreaterEqual(len(denied), 1, "capture was reused, not fresh -- vacuous test")
        self.assertGreaterEqual(payload.get("count", 0), 1, payload)
        self.assertTrue(any(hit.get("file") == "a.py" for hit in payload["results"]), payload)
        omitted = payload.get("snapshot_omitted_files")
        self.assertIsInstance(omitted, dict, payload)
        self.assertIn("held.lock", omitted)
        self.assertIn("Permission denied", omitted["held.lock"])
        self.assertEqual(payload.get("snapshot_omitted_count"), 1)
        self.assertIn("snapshot_omitted_hint", payload)



class TestCarryForwardLifecycle(_QuarantineBase):
    """Round-1 HIGH finding: an omission that stays effective must be surfaced
    by EVERY later generation/search until self-heal -- not only the publish
    whose capture failed. The deny stays active across ALL publishes below
    (held lock continuously held; a released lock proves nothing)."""

    def _assert_disclosed(self, manifest: dict) -> None:
        omitted = manifest.get("snapshot_omitted_files")
        self.assertIsInstance(omitted, dict, manifest)
        self.assertIn("held.lock", omitted)
        self.assertIn("Permission denied", omitted["held.lock"])

    def _assert_search_discloses(self, expected_snapshot_id: str) -> None:
        raw = asyncio.run(search_module.search_code(
            query="ALPHA_TOKEN", path=str(self.root),
            project_path=str(self.root), mode="text"))
        payload = json.loads(raw)
        self.assertTrue(payload.get("ok"), payload)
        self.assertGreaterEqual(payload.get("count", 0), 1, payload)
        self.assertEqual(payload.get("snapshot_id"), expected_snapshot_id)
        omitted = payload.get("snapshot_omitted_files")
        self.assertIsInstance(omitted, dict, payload)
        self.assertIn("held.lock", omitted)
        self.assertIn("Permission denied", omitted["held.lock"])
        self.assertEqual(payload.get("snapshot_omitted_count"), 1)
        self.assertIn("snapshot_omitted_hint", payload)
    def test_write_path_three_publishes_keep_disclosing_then_self_heal(self) -> None:
        denied: list = []
        index = self._index()
        with self._deny_held_lock_reads(denied):
            # Publish 1: fresh full walk -- capture fails, quarantine recorded.
            first = self._publish(index=index)
            self._assert_disclosed(self._manifest(first))
            self.assertIn("held.lock", index.get("snapshot_omitted_files", {}))
            # Publish 2: incremental fast path touching a DIFFERENT file. The
            # held lock is never re-captured here; the omission must survive
            # with the reason the INDEX side recorded (carry-forward, not a
            # fresh capture error).
            (self.root / "a.py").write_bytes(b"ALPHA_TOKEN = 11\n")
            index = self._index(relatives=("a.py", "b.py"))
            index["snapshot_omitted_files"] = {"held.lock": "held by writer"}
            second = self._publish(index=index, changed_paths={"a.py": "modified"})
            self.assertNotEqual(second, first)
            second_manifest = self._manifest(second)
            self.assertEqual(
                second_manifest.get("snapshot_omitted_files"),
                {"held.lock": "held by writer"},
            )
            # Publish 3: authoritative full walk. held.lock is filtered out of
            # the walk by the caller's omission-aware include_file (the real
            # write-path lambda); the INDEX-side omission must still reach the
            # manifest identity.
            third = self._publish(
                index=index,
                include_file=lambda path: (
                    path.suffix in {".py", ".lock"}
                    and path.name not in index.get("snapshot_omitted_files", {})),
            )
            self.assertNotEqual(third, second)
            self.assertEqual(
                self._manifest(third).get("snapshot_omitted_files"),
                {"held.lock": "held by writer"},
            )
        self.assertGreaterEqual(len(denied), 1)

        # Self-heal: the writer releases the lock, the INDEX side recovers the
        # file via the existing patch mechanism, and the next publish captures
        # it -- the omission disappears from BOTH sides.
        (self.root / "held.lock").write_bytes(b"012")
        payload = (self.root / "held.lock").read_bytes()
        stat_result = (self.root / "held.lock").stat()
        sm._index_apply_patch(index, {
            "file": "held.lock",
            "hash": hashlib.md5(payload).hexdigest(),
            "size_bytes": len(payload),
            "mtime": stat_result.st_mtime,
            "group": "source",
        }, False)
        fourth = self._publish(index=index)
        healed = self._manifest(fourth)
        self.assertEqual(
            {record["path"] for record in healed["files"]},
            {"a.py", "b.py", "held.lock"},
        )
        self.assertNotIn("snapshot_omitted_files", healed)
        self.assertNotIn("snapshot_omitted_files", index)

    def test_search_path_three_publishes_keep_disclosing_then_self_heal(self) -> None:
        denied: list = []
        with self._deny_held_lock_reads(denied):
            # Publish 1: fresh full walk, index=None (the search-side shape).
            first = self._publish()
            self._assert_disclosed(self._manifest(first))
            # Publish 2: incremental fast path touching a DIFFERENT file; the
            # prior manifest's omission must carry forward with no INDEX.
            (self.root / "a.py").write_bytes(b"ALPHA_TOKEN = 11\n")
            second = self._publish(changed_paths={"a.py": "modified"})
            self.assertNotEqual(second, first)
            self._assert_disclosed(self._manifest(second))
            # Search 2 pins generation 2 (CURRENT) BEFORE publish 3 exists. Its
            # publish never re-captured the locked file; the carried-forward
            # omission must still surface with count + hint.
            self._assert_search_discloses(second)
            # Publish 3: full walk again; the lock is still denied (fresh
            # capture fails again) and the omission stays disclosed.
            third = self._publish()
            self.assertNotEqual(third, second)
            self._assert_disclosed(self._manifest(third))
            # Search 3 pins generation 3 and must surface the omission too.
            self._assert_search_discloses(third)
        self.assertGreaterEqual(len(denied), 2)
        # Self-heal on the search path: release the lock; the next full walk
        # captures the file and the omission disappears.
        (self.root / "held.lock").write_bytes(b"012")
        fourth = self._publish()
        healed = self._manifest(fourth)
        self.assertEqual(
            {record["path"] for record in healed["files"]},
            {"a.py", "b.py", "held.lock"},
        )
        self.assertNotIn("snapshot_omitted_files", healed)


    def test_search_path_removed_source_clears_carried_omission(self) -> None:
        denied: list = []
        with self._deny_held_lock_reads(denied):
            first = self._publish()
        self._assert_disclosed(self._manifest(first))
        # The source is deleted outside [A]; the next full walk no longer sees
        # it, so the carried-forward omission has nothing left to disclose.
        (self.root / "held.lock").unlink()
        second = self._publish()
        healed = self._manifest(second)
        self.assertEqual(
            {record["path"] for record in healed["files"]},
            {"a.py", "b.py"},
        )
        self.assertNotIn("snapshot_omitted_files", healed)

if __name__ == "__main__":
    unittest.main()
