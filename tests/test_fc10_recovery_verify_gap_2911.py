"""TOOLA F-C10 (2026-11-30): recovery no longer re-hashes every CURRENT blob.

WHY these tests exist (the defect they encode):
_recover_locked's _load_manifest call omitted verify_blobs -> default True ->
re-read + SHA256 EVERY blob of the CURRENT generation while holding STATE.lock
on EVERY publish (41 folder: 3812 blobs / 155.6 MB; quiet 0.6-1.25 s, USB load
5-12.2 s = ~95% of snapshot_prepare). Design review variant (a): pass
verify_blobs=False at that ONE call site. Safety net kept:
- manifest/pointer corruption still caught by expected_sha256 -> pointer recovery;
- fresh blobs re-hashed at the commit gate (_fresh_blobs);
- reused blobs verified lazily at serve (SnapshotPin.read_bytes, fails loud).
Accepted gap: a reused blob corrupted out-of-band is detected at next SERVE of
that file, not at next publish. No wrong content is ever served.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from orchestrator import search_snapshots as ss  # noqa: E402


class TestFC10RecoveryVerifyGap(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="fc10_2911_"))
        (self.root / "a.py").write_text("GEN_A\n", encoding="utf-8")
        (self.root / "b.py").write_text("GEN_B\n", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def _publish(self) -> str:
        return ss.publish_snapshot(
            self.root,
            include_file=lambda path: path.suffix == ".py",
            skip_dir=lambda name: name.startswith("."),
            index=None,
        )

    def _store(self) -> Path:
        return ss.snapshot_store_path(self.root)

    def test_recovery_loads_manifest_without_blob_verify(self) -> None:
        """The ONE changed call site: recovery asks verify_blobs=False."""
        self._publish()
        seen = []
        real = ss._load_manifest

        def spy(store, snapshot_id, expected_sha256="", *, verify_blobs=True, deadline_at=None):
            seen.append(verify_blobs)
            return real(store, snapshot_id, expected_sha256,
                        verify_blobs=verify_blobs, deadline_at=deadline_at)

        with mock.patch.object(ss, "_load_manifest", side_effect=spy):
            result = ss.recover_snapshot_store(self.root)
        self.assertTrue(result["ok"])
        self.assertEqual(seen, [False], "recovery must not re-hash CURRENT blobs")

    def test_publish_prepare_does_not_sweep_blob_hashes(self) -> None:
        """Warm publish (all blobs reused): no blob read may happen inside
        _recover_locked. Before the fix it re-read every CURRENT blob."""
        self._publish()
        store = self._store()
        blob_dir = store / "blobs"
        reads = []
        real_read = Path.read_bytes
        real_recover = ss._recover_locked
        inside = {"on": False}

        def recover_spy(*a, **k):
            inside["on"] = True
            try:
                return real_recover(*a, **k)
            finally:
                inside["on"] = False

        def counted_in_recovery(path):
            data = real_read(path)
            if inside["on"]:
                try:
                    path.relative_to(blob_dir)
                    reads.append(str(path))
                except ValueError:
                    pass
            return data

        with mock.patch.object(ss, "_recover_locked", side_effect=recover_spy), \
                mock.patch.object(Path, "read_bytes", counted_in_recovery):
            second = self._publish()
        self.assertTrue(second)
        self.assertEqual(reads, [], "recovery re-read CURRENT blobs on a warm publish")

    def test_injection_a_corrupt_manifest_still_recovers_pointer(self) -> None:
        """Corrupt CURRENT's MANIFEST.json bytes IN PLACE (pointer intact):
        the expected_sha256 check at the recovery load must STILL fire with
        verify_blobs=False and trigger _recover_current_pointer, which
        re-points to a valid READY generation (the older one -- the corrupt
        generation now fails its own manifest-hash validation)."""
        first = self._publish()
        (self.root / "a.py").write_text("GEN_A2\n", encoding="utf-8")
        second = self._publish()
        self.assertNotEqual(first, second)
        store = self._store()
        manifest_path = store / "generations" / second / "MANIFEST.json"
        data = bytearray(manifest_path.read_bytes())
        data[-2] ^= 0xFF  # flip a byte inside the JSON, size unchanged
        manifest_path.write_bytes(bytes(data))
        result = ss.recover_snapshot_store(self.root)
        self.assertTrue(result["recovered_current"])
        self.assertEqual(result["snapshot_id"], first)
        self.assertEqual(ss.current_snapshot_id(self.root), first)
        with ss.pin_current_snapshot(self.root) as pin:
            self.assertEqual(pin.snapshot_id, first)
            self.assertEqual(pin.read_bytes("a.py"), b"GEN_A\r\n")

    def test_injection_b_reused_blob_corrupt_publish_ok_serve_fails_loud(self) -> None:
        """Accepted gap, BOTH halves: flip a byte in a reused blob (size
        unchanged) -> publish succeeds (no publish-time sweep), but the next
        SnapshotPin.read_bytes of that file raises SnapshotIntegrityError
        naming the file. No wrong content is served."""
        self._publish()
        store = self._store()
        with ss.pin_current_snapshot(self.root) as pin:
            record = next(r for r in pin.manifest["files"] if r["path"] == "a.py")
        blob = ss._blob_path(store, record["blob_sha256"])
        payload = bytearray(blob.read_bytes())
        payload[0] ^= 0xFF
        blob.write_bytes(bytes(payload))
        # Half 1: publish succeeds despite the corrupt reused blob.
        (self.root / "b.py").write_text("GEN_B2\n", encoding="utf-8")
        second = self._publish()
        self.assertTrue(second)
        # Half 2: serve of the corrupt file fails loud, naming the file.
        with ss.pin_current_snapshot(self.root) as pin:
            with self.assertRaisesRegex(ss.SnapshotIntegrityError, r"a\.py"):
                pin.read_bytes("a.py")
            # The untouched file still serves correctly.
            self.assertEqual(pin.read_bytes("b.py"), (self.root / "b.py").read_bytes())

    def test_injection_c_fresh_blob_corrupt_before_commit_gate(self) -> None:
        """A freshly-written blob corrupted AFTER _write_blob but BEFORE the
        commit gate is still caught by the _fresh_blobs re-hash."""
        real_write_blob = ss._write_blob

        def corrupting_write_blob(store, digest, payload, *, deadline_at=None):
            dest = real_write_blob(store, digest, payload, deadline_at=deadline_at)
            data = bytearray(dest.read_bytes())
            data[0] ^= 0xFF
            dest.write_bytes(bytes(data))
            return dest

        with mock.patch.object(ss, "_write_blob", side_effect=corrupting_write_blob):
            with self.assertRaisesRegex(ss.SnapshotIntegrityError, "blob hash mismatch"):
                self._publish()
        # CURRENT was never committed.
        self.assertIsNone(ss.current_snapshot_id(self.root))


if __name__ == "__main__":
    unittest.main()
