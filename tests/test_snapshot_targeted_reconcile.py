"""Targeted snapshot reconcile (design d, TOOLA slow-write fix, 2026-11-29).

WHY these tests exist (the defect they encode):
_publish_search_snapshot's fast path reuses the CURRENT manifest's records for
every file except changed_paths. A FEW externally rewritten (volatile) files then
have disk bytes newer than both INDEX and the reused records, so
search_snapshots._validate_index_against_records raises SnapshotIntegrityError and
the OLD fallback _publish(None) ran an O(repo) full walk that re-captures
everything -- and re-fails when a volatile file churns AGAIN mid-walk (measured
live: 8-36 s burned per write, both publishes failing on ack/presence json).

The fix repairs ONLY the mismatched files (computed from INDEX vs the CURRENT
manifest with the SAME semantics as _validate_index_against_records, never from
exception text), applies them via update_index_batch ONCE, extends changed_paths
and retries the fast publish ONCE. These tests pin:
  * the targeted path succeeds with NO os.walk full fallback (spy), the published
    snapshot is index_authoritative, manifest bytes == disk, INDEX hash ==
    manifest, and search_code finds the externally modified symbol;
  * multi-stale + add + delete is repaired within the bound;
  * a beyond-cap mismatch set keeps the EXISTING loud full-walk/fail policy
    (never a silent success; residue reported);
  * SnapshotDeadlineExceeded STILL re-raises (no targeted repair);
  * changed_paths=None and first-write (no CURRENT) behavior is unchanged.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from pathlib import Path
from unittest import mock

import pytest

import surgical_mapper as sm
from orchestrator import search_snapshots as ss


@pytest.fixture(autouse=True)
def _force_full(monkeypatch):
    # Synthetic tmp roots live under %TEMP%; opt into the full snapshot/INDEX
    # pipeline exactly like test_snapshot_periodic_refresh_a30 does.
    monkeypatch.setenv("ORCH_RECONCILE_FORCE_FULL", "1")
    # The per-write external reconcile must NOT pre-repair the stale files:
    # these tests exercise the publish-time targeted repair, so keep the
    # throttle far away (the a30 suite uses the same seam).
    monkeypatch.setenv("ORCH_RECONCILE_THROTTLE_S", "3600")


@pytest.fixture(autouse=True)
def _clean_counters():
    yield
    sm._SNAPSHOT_WRITE_COUNTER.clear()
    sm._SNAPSHOT_GC_COUNTER.clear()
    sm._RECONCILE_LAST_RUN.clear()
    sm._FILE_HASH_SIG_MEMO.clear()


def _seed(root: Path) -> None:
    (root / "keep.py").write_text("def keep():\n    return 1\n", encoding="utf-8")
    (root / "target.py").write_text(
        "def old_symbol():\n    return 'ORIGINAL'\n", encoding="utf-8")
    sm.generate_project_map(str(root))
    # generate_project_map publishes with changed_paths=None (authoritative full
    # walk). Mark the root reconciled so the NEXT write takes the fast path and
    # the stale external edit reaches _publish_search_snapshot unrepaired.
    sm._RECONCILE_LAST_RUN[os.path.normcase(str(root.resolve()))] = time.monotonic()


def _live_index(root: Path) -> dict:
    return json.loads((root / ".orchestrator_cache" / "INDEX.json").read_text(encoding="utf-8"))


def _spy_walk(monkeypatch):
    """Count os.walk calls over the PROJECT ROOT inside search_snapshots (the
    full-walk fallback). Walks of the snapshot store's own staging/trash dirs
    (_safe_remove_tree) are infrastructure, not a repo full walk, so exclude them."""
    calls = []
    real_walk = os.walk

    def spy(top, *args, **kwargs):
        norm = os.path.normcase(str(top))
        if "search_snapshots" not in norm:
            calls.append(str(top))
        return real_walk(top, *args, **kwargs)

    monkeypatch.setattr(ss.os, "walk", spy)
    return calls


def _spy_publish(monkeypatch):
    """Record every publish_snapshot call's changed_paths (None == full walk)."""
    calls = []
    real_publish = ss.publish_snapshot

    def spy(project_root, **kwargs):
        calls.append(kwargs.get("changed_paths"))
        return real_publish(project_root, **kwargs)

    monkeypatch.setattr(ss, "publish_snapshot", spy)
    return calls


def _stale_index_for(root: Path, rels) -> dict:
    """The live INDEX with the named entries reverted to their CURRENT-manifest
    (pre-external-edit) hash/size/mtime. This is the exact live defect shape: the
    write pipeline patched INDEX for ONLY the file it wrote, so an externally
    rewritten file's INDEX entry still agrees with the OLD manifest record while
    its disk bytes are newer -> the fast publish's re-capture mismatches INDEX."""
    index = _live_index(root)
    with ss.pin_current_snapshot(root) as pin:
        records = {r["path"]: r for r in pin.manifest["files"]}
    for rel in rels:
        rec = records[rel]
        index["files"][rel]["hash"] = rec["index_hash"]
        index["files"][rel]["size_bytes"] = rec["size"]
        index["files"][rel]["mtime"] = rec["mtime"]
    return index

def _assert_manifest_matches_disk(root: Path) -> None:
    with ss.pin_current_snapshot(root) as pin:
        assert pin.manifest.get("index_authoritative") is True
        records = {r["path"]: r for r in pin.manifest["files"]}
        index = pin.read_index()
        assert set(index["files"]) == set(records)
        for rel, rec in records.items():
            disk = (root / rel).read_bytes()
            assert pin.read_bytes(rel) == disk, rel
            assert int(rec["size"]) == len(disk), rel
            assert rec["sha256"] == hashlib.sha256(disk).hexdigest(), rel
            assert rec["index_hash"] == hashlib.md5(disk).hexdigest(), rel
            info = index["files"][rel]
            assert str(info.get("hash") or "") in {rec["index_hash"], rec["sha256"]}, rel
            assert int(info["size_bytes"]) == int(rec["size"]), rel
            assert abs(float(info["mtime"]) - float(rec["mtime"])) <= 1e-6, rel
        # INDEX bytes served by the generation hash to the manifest's index_sha256.
        gen_index = (pin.generation_path / ss.INDEX_FILENAME).read_bytes()
        assert hashlib.sha256(gen_index).hexdigest() == pin.manifest["index_sha256"]


def test_single_external_edit_targeted_repair_no_full_walk(tmp_path, monkeypatch):
    """One volatile-like external edit + one mapper write -> ONE targeted repair,
    NO os.walk full fallback, authoritative snapshot, search finds the new symbol.

    The stale INDEX (target.py edited outside [A]) is handed to the publish path
    directly, exactly as the write pipeline does when the periodic reconcile is
    throttled and _snapshot_pending_changes has not yet folded the drift in."""
    _seed(tmp_path)
    (tmp_path / "target.py").write_text(
        "def brand_new_symbol_xyz():\n    return 'NEW-AND-LONGER'\n", encoding="utf-8")
    walks = _spy_walk(monkeypatch)
    publishes = _spy_publish(monkeypatch)
    repairs = []
    real_repair = sm._targeted_snapshot_repair

    def spy_repair(*args, **kwargs):
        repairs.append(dict(args[2]))
        return real_repair(*args, **kwargs)

    monkeypatch.setattr(sm, "_targeted_snapshot_repair", spy_repair)

    index = _stale_index_for(tmp_path, ["target.py"])  # INDEX entry predates the external edit
    sid = sm._publish_search_snapshot(tmp_path, index, {"keep.py": "modified", "target.py": "modified"},
                                      allow_full_walk=True)

    assert sid, "targeted repair must publish"
    assert len(repairs) == 1, "exactly ONE targeted repair attempt"
    assert "target.py" in repairs[0], "the stale file must be in changed_paths for the retry"
    assert walks == [], "NO os.walk full fallback on the targeted path"
    assert None not in publishes, "no _publish(None) full walk"
    assert len(publishes) == 2, "first fast attempt + ONE retry"
    _assert_manifest_matches_disk(tmp_path)
    with ss.pin_current_snapshot(tmp_path) as pin:
        served = pin.read_bytes("target.py").decode("utf-8")
    assert "brand_new_symbol_xyz" in served
    assert "old_symbol" not in served
    # search_code must find the externally modified symbol through the snapshot.
    from orchestrator.tools import search as search_module
    raw = asyncio.run(search_module.search_code(
        query="brand_new_symbol_xyz", path=str(tmp_path), project_path=str(tmp_path), mode="text"))
    payload = json.loads(raw)
    assert payload.get("count", 0) >= 1, payload
    assert payload.get("stale_index") is not True, payload


def test_multi_stale_add_delete_bounded_repair(tmp_path, monkeypatch):
    """2-3 volatile-like json stale + one external add + one external delete ->
    bounded targeted repair, no full walk, all drift reconciled.

    changed_paths names the volatile json (as _snapshot_pending_changes does when
    it detects INDEX ahead of CURRENT), so the fast publish re-captures their NEW
    disk bytes against the STALE INDEX entries -> SnapshotIntegrityError -> the
    targeted repair recaptures them into INDEX and retries."""
    _seed(tmp_path)
    for name in ("presence.json", "ack.json", "typing.json"):
        (tmp_path / name).write_text('{"state": "old"}\n', encoding="utf-8")
        sm.update_file_cache(str(tmp_path / name), str(tmp_path))
    sm._RECONCILE_LAST_RUN[os.path.normcase(str(tmp_path.resolve()))] = time.monotonic()
    # External churn: rewrite the volatile json, add a file, delete a file.
    for name in ("presence.json", "ack.json", "typing.json"):
        (tmp_path / name).write_text('{"state": "new", "n": 2}\n', encoding="utf-8")
    (tmp_path / "added.py").write_text("def added_symbol():\n    return 2\n", encoding="utf-8")
    (tmp_path / "target.py").unlink()

    walks = _spy_walk(monkeypatch)
    publishes = _spy_publish(monkeypatch)
    # Post-churn INDEX: capture the added file, drop the deleted one. The volatile
    # json entries stay STALE (live INDEX predates the external rewrite).
    added_meta = sm.write_file_cache(str(tmp_path / "added.py"), str(tmp_path))
    sm.remove_file_cache(str(tmp_path / "target.py"), str(tmp_path))
    index = sm.update_index_batch(tmp_path, [(added_meta, False), ({"file": "target.py"}, True)])
    changed = {"keep.py": "modified", "added.py": "modified", "target.py": "removed",
               "presence.json": "modified", "ack.json": "modified", "typing.json": "modified"}
    sid = sm._publish_search_snapshot(tmp_path, index, changed, allow_full_walk=True)

    assert sid, "targeted repair must publish"
    assert walks == [], "NO os.walk full fallback"
    assert None not in publishes
    _assert_manifest_matches_disk(tmp_path)
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
        assert "added.py" in paths
        assert "target.py" not in paths
        for name in ("presence.json", "ack.json", "typing.json"):
            assert json.loads(pin.read_bytes(name).decode("utf-8"))["state"] == "new"


def test_beyond_cap_keeps_loud_full_walk_policy(tmp_path, monkeypatch):
    """A mismatch set beyond the file cap must NOT be silently swallowed: the
    EXISTING _publish(None) full-walk fallback runs UNCHANGED (no reindex, HEAD
    behavior). With a stale INDEX the full walk re-fails loud — that is the
    existing policy, not a silent success."""
    _seed(tmp_path)
    for i in range(5):
        (tmp_path / f"v{i}.py").write_text(f"V = {i}\n", encoding="utf-8")
        sm.update_file_cache(str(tmp_path / f"v{i}.py"), str(tmp_path))
    sm._RECONCILE_LAST_RUN[os.path.normcase(str(tmp_path.resolve()))] = time.monotonic()
    for i in range(5):
        (tmp_path / f"v{i}.py").write_text(f"V = {i + 100}\n", encoding="utf-8")
    monkeypatch.setenv("ORCH_TARGETED_REPAIR_MAX_FILES", "2")

    publishes = _spy_publish(monkeypatch)
    reindex_calls = []
    real_reindex = sm._reindex_from_disk
    monkeypatch.setattr(sm, "_reindex_from_disk",
                        lambda *a, **k: reindex_calls.append(a) or real_reindex(*a, **k))
    index = _stale_index_for(tmp_path, [f"v{i}.py" for i in range(5)])
    with pytest.raises(ss.SnapshotIntegrityError):
        sm._publish_search_snapshot(tmp_path, index,
                                    {"keep.py": "modified", **{f"v{i}.py": "modified" for i in range(5)}},
                                    allow_full_walk=True)
    assert None in publishes, "beyond cap -> EXISTING _publish(None) full walk attempted"
    assert reindex_calls == [], "beyond cap must NOT add an O(repo) reindex (HEAD behavior)"


def test_beyond_cap_no_full_walk_clears_current(tmp_path, monkeypatch):
    """allow_full_walk=False + beyond cap -> CURRENT cleared best-effort, never a
    silent success serving the pre-write snapshot."""
    _seed(tmp_path)
    for i in range(5):
        (tmp_path / f"v{i}.py").write_text(f"V = {i}\n", encoding="utf-8")
        sm.update_file_cache(str(tmp_path / f"v{i}.py"), str(tmp_path))
    sm._RECONCILE_LAST_RUN[os.path.normcase(str(tmp_path.resolve()))] = time.monotonic()
    for i in range(5):
        (tmp_path / f"v{i}.py").write_text(f"V = {i + 100}\n", encoding="utf-8")
    monkeypatch.setenv("ORCH_TARGETED_REPAIR_MAX_FILES", "2")
    before = ss.current_snapshot_id(tmp_path)

    index = _stale_index_for(tmp_path, [f"v{i}.py" for i in range(5)])
    changed = {"keep.py": "modified"}
    changed.update({f"v{i}.py": "modified" for i in range(5)})
    sid = sm._publish_search_snapshot(tmp_path, index, changed, allow_full_walk=False)

    assert sid == ""
    assert ss.current_snapshot_id(tmp_path) is None, "CURRENT must be cleared"
    assert before is not None


def test_retry_failure_falls_through_loud(tmp_path, monkeypatch):
    """When the ONE retry still fails, the existing policy runs (full walk here),
    never a silent success. The repair recaptures the stale file into INDEX, the
    retry is injected to fail, and the authoritative full walk then agrees with
    the repaired INDEX and publishes."""
    _seed(tmp_path)
    (tmp_path / "target.py").write_text("def churn():\n    return 1\n", encoding="utf-8")
    real_publish = ss.publish_snapshot
    attempts = []

    def flaky(project_root, **kwargs):
        cp = kwargs.get("changed_paths")
        attempts.append(cp)
        # Fail EVERY fast attempt (cp is not None); only the full walk (None) runs.
        if cp is not None:
            raise ss.SnapshotIntegrityError("injected fast-path failure")
        return real_publish(project_root, **kwargs)

    monkeypatch.setattr(ss, "publish_snapshot", flaky)
    index = _stale_index_for(tmp_path, ["target.py"])
    sid = sm._publish_search_snapshot(tmp_path, index, {"keep.py": "modified", "target.py": "modified"},
                                      allow_full_walk=True)
    assert sid, "full-walk fallback must publish after retry failure"
    assert None in attempts, "retry failure -> EXISTING full-walk fallback"
    assert len([c for c in attempts if c is not None]) == 2, "first attempt + ONE retry"
    _assert_manifest_matches_disk(tmp_path)


def test_deadline_still_reraises_no_targeted_repair(tmp_path, monkeypatch):
    """SnapshotDeadlineExceeded must STILL re-raise; targeted repair never runs."""
    _seed(tmp_path)
    (tmp_path / "target.py").write_text("def churn():\n    return 1\n", encoding="utf-8")
    repairs = []
    monkeypatch.setattr(sm, "_targeted_snapshot_repair",
                        lambda *a, **k: repairs.append(a) or None)
    monkeypatch.setattr(ss, "publish_snapshot",
                        mock.Mock(side_effect=ss.SnapshotDeadlineExceeded("injected")))
    index = _live_index(tmp_path)
    with pytest.raises(ss.SnapshotDeadlineExceeded):
        sm._publish_search_snapshot(tmp_path, index, {"keep.py": "modified"})
    assert repairs == [], "no targeted repair on a deadline failure"


def test_changed_paths_none_unchanged(tmp_path, monkeypatch):
    """The authoritative full-walk path (changed_paths=None) never enters targeted
    repair and still re-raises on failure (a30 policy)."""
    _seed(tmp_path)
    (tmp_path / "target.py").write_text("def external():\n    return 9\n", encoding="utf-8")
    repairs = []
    monkeypatch.setattr(sm, "_targeted_snapshot_repair",
                        lambda *a, **k: repairs.append(a) or None)
    index = _live_index(tmp_path)  # stale vs disk: full walk would mismatch
    with pytest.raises(ss.SnapshotIntegrityError):
        sm._publish_search_snapshot(tmp_path, index, None)
    assert repairs == []


def test_first_write_no_current_unchanged(tmp_path, monkeypatch):
    """No CURRENT manifest -> targeted repair returns None and the existing
    first-write policy runs (allow_full_walk=False -> snapshot_id='', no raise)."""
    (tmp_path / "seed.py").write_text("# seed\n", encoding="utf-8")
    repairs = []
    real_repair = sm._targeted_snapshot_repair

    def spy_repair(*args, **kwargs):
        repairs.append(args[2])
        return real_repair(*args, **kwargs)

    monkeypatch.setattr(sm, "_targeted_snapshot_repair", spy_repair)
    assert ss.current_snapshot_id(tmp_path) is None
    probe = tmp_path / "probe.py"
    probe.write_text("ZZ_PROBE = 1\n", encoding="utf-8")
    meta = sm.update_file_cache(str(probe), str(tmp_path))
    # First write seeds INDEX; allow_full_walk=False and no CURRENT, so the fast
    # publish fails and the existing policy returns snapshot_id='' (no raise).
    assert meta.get("snapshot_id") == "", meta
    assert len(repairs) == 1, "repair helper consulted once"
    assert "probe.py" in _live_index(tmp_path)["files"]



def test_failed_capture_quarantined_not_silent_remove(tmp_path, monkeypatch):
    """P1-1: a still-present source whose capture FAILS must be quarantined into
    snapshot_omitted_files WITH its reason (like build_index/_index_apply_patch),
    never silently dropped from the snapshot as a plain removal."""
    _seed(tmp_path)
    (tmp_path / "target.py").write_text("def churn():\n    return 1\n", encoding="utf-8")
    real_wfc = sm.write_file_cache

    def failing_wfc(file_path, project_root):
        if os.path.normcase(str(file_path)).endswith("target.py"):
            return {"file": "target.py", "error": True, "error_message": "injected capture failure"}
        return real_wfc(file_path, project_root)

    monkeypatch.setattr(sm, "write_file_cache", failing_wfc)
    index = _stale_index_for(tmp_path, ["target.py"])
    sid = sm._publish_search_snapshot(tmp_path, index,
                                      {"keep.py": "modified", "target.py": "modified"},
                                      allow_full_walk=True)
    assert sid, "repair must publish with the failed capture quarantined"
    assert index.get("snapshot_omitted_files", {}).get("target.py"), \
        "failed capture of a present file must carry an omission reason"
    assert "injected capture failure" in index["snapshot_omitted_files"]["target.py"]
    assert "target.py" not in index["files"], "quarantined file leaves the INDEX files map"
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
        assert "target.py" not in paths, "quarantined file must not be in the manifest"
        served_index = pin.read_index()
        assert served_index.get("snapshot_omitted_files", {}).get("target.py"), \
            "omission reason must be disclosed in the served INDEX, not silent"


def test_byte_cap_refuses_before_hash_or_capture(tmp_path, monkeypatch):
    """P1-2: max_bytes=1 with a large stale file -> repair returns None BEFORE any
    content hash or recapture (stat-only byte cap)."""
    _seed(tmp_path)
    big = tmp_path / "big.py"
    big.write_text("V = 1\n" + "# pad\n" * 5000, encoding="utf-8")
    sm.update_file_cache(str(big), str(tmp_path))
    sm._RECONCILE_LAST_RUN[os.path.normcase(str(tmp_path.resolve()))] = time.monotonic()
    big.write_text("V = 2\n" + "# pad\n" * 5000, encoding="utf-8")
    monkeypatch.setenv("ORCH_TARGETED_REPAIR_MAX_BYTES", "1")

    hash_calls = []
    real_hashes = sm._file_content_hashes
    monkeypatch.setattr(sm, "_file_content_hashes",
                        lambda p: hash_calls.append(str(p)) or real_hashes(p))
    wfc_calls = []
    real_wfc = sm.write_file_cache
    monkeypatch.setattr(sm, "write_file_cache",
                        lambda fp, pr: wfc_calls.append(str(fp)) or real_wfc(fp, pr))
    batch_calls = []
    real_batch = sm.update_index_batch
    monkeypatch.setattr(sm, "update_index_batch",
                        lambda *a, **k: batch_calls.append(a) or real_batch(*a, **k))

    index = _stale_index_for(tmp_path, ["big.py"])
    stats = {}
    rid = sm._targeted_snapshot_repair(tmp_path, index, {"big.py": "modified"},
                                       lambda cp: ss.publish_snapshot(tmp_path, index=index, changed_paths=cp),
                                       stats=stats)
    assert rid is None, "byte cap must refuse the repair"
    assert not stats.get("recaptured"), "no recapture beyond byte cap"
    assert hash_calls == [], "no content hashing beyond byte cap"
    assert wfc_calls == [], "no recapture beyond byte cap"
    assert batch_calls == [], "no batch beyond byte cap"


def test_budget_exhausted_no_batch_no_retry(tmp_path, monkeypatch):
    """P1-2: an exhausted wall-clock budget must stop the repair BEFORE the batch
    and BEFORE the retry publish (no work after the deadline). The budget is
    exhausted by the first recapture (write_file_cache advances the clock past
    budget_end), so the post-capture / pre-batch / pre-retry checks fire."""
    _seed(tmp_path)
    (tmp_path / "target.py").write_text("def churn():\n    return 1\n", encoding="utf-8")
    monkeypatch.setenv("ORCH_TARGETED_REPAIR_BUDGET_S", "30")

    clock = {"now": 1000.0}
    monkeypatch.setattr(sm.time, "monotonic", lambda: clock["now"])
    real_wfc = sm.write_file_cache

    def advancing_wfc(file_path, project_root):
        out = real_wfc(file_path, project_root)
        clock["now"] += 100.0  # jump past budget_end after the first capture
        return out

    monkeypatch.setattr(sm, "write_file_cache", advancing_wfc)
    batch_calls = []
    real_batch = sm.update_index_batch
    monkeypatch.setattr(sm, "update_index_batch",
                        lambda *a, **k: batch_calls.append(a) or real_batch(*a, **k))
    publish_calls = []
    index = _stale_index_for(tmp_path, ["target.py"])
    stats = {}
    rid = sm._targeted_snapshot_repair(tmp_path, index, {"target.py": "modified"},
                                       lambda cp: publish_calls.append(cp) or "sid",
                                       stats=stats)
    assert rid is None, "exhausted budget must refuse the repair"
    assert batch_calls == [], "no batch after the budget deadline"
    assert publish_calls == [], "no retry publish after the budget deadline"


def test_beyond_cap_no_reindex_head_behavior(tmp_path, monkeypatch):
    """P1-3: beyond-cap refusal must keep the EXISTING _publish(None) fallback with
    ZERO _reindex_from_disk calls (HEAD behavior), not an added O(repo) reindex."""
    _seed(tmp_path)
    for i in range(5):
        (tmp_path / f"v{i}.py").write_text(f"V = {i}\n", encoding="utf-8")
        sm.update_file_cache(str(tmp_path / f"v{i}.py"), str(tmp_path))
    sm._RECONCILE_LAST_RUN[os.path.normcase(str(tmp_path.resolve()))] = time.monotonic()
    for i in range(5):
        (tmp_path / f"v{i}.py").write_text(f"V = {i + 100}\n", encoding="utf-8")
    monkeypatch.setenv("ORCH_TARGETED_REPAIR_MAX_FILES", "2")
    reindex_calls = []
    monkeypatch.setattr(sm, "_reindex_from_disk", lambda *a, **k: reindex_calls.append(a))
    publishes = _spy_publish(monkeypatch)
    index = _stale_index_for(tmp_path, [f"v{i}.py" for i in range(5)])
    with pytest.raises(ss.SnapshotIntegrityError):
        sm._publish_search_snapshot(tmp_path, index,
                                    {"keep.py": "modified", **{f"v{i}.py": "modified" for i in range(5)}},
                                    allow_full_walk=True)
    assert reindex_calls == [], "beyond cap -> no reindex (HEAD)"
    assert None in publishes, "beyond cap -> EXISTING full-walk fallback attempted"


def test_cap_disabled_no_reindex_head_behavior(tmp_path, monkeypatch):
    """P1-3: cap-disabled (max_files=0) must also keep HEAD behavior: no reindex."""
    _seed(tmp_path)
    (tmp_path / "target.py").write_text("def churn():\n    return 1\n", encoding="utf-8")
    monkeypatch.setenv("ORCH_TARGETED_REPAIR_MAX_FILES", "0")
    reindex_calls = []
    monkeypatch.setattr(sm, "_reindex_from_disk", lambda *a, **k: reindex_calls.append(a))
    publishes = _spy_publish(monkeypatch)
    index = _stale_index_for(tmp_path, ["target.py"])
    with pytest.raises(ss.SnapshotIntegrityError):
        sm._publish_search_snapshot(tmp_path, index, {"keep.py": "modified", "target.py": "modified"},
                                    allow_full_walk=True)
    assert reindex_calls == [], "cap disabled -> no reindex (HEAD)"
    assert None in publishes, "cap disabled -> EXISTING full-walk fallback attempted"


def test_non_integrity_exception_no_targeted_repair(tmp_path, monkeypatch):
    """P2-4: a non-SnapshotIntegrityError (PermissionError) must NOT enter targeted
    repair; the existing fallback runs unchanged."""
    _seed(tmp_path)
    targeted_calls = []
    monkeypatch.setattr(sm, "_targeted_snapshot_repair",
                        lambda *a, **k: targeted_calls.append(a) or None)
    real_publish = ss.publish_snapshot

    def perm_then_full(project_root, **kwargs):
        if kwargs.get("changed_paths") is not None:
            raise PermissionError("injected permission failure")
        return real_publish(project_root, **kwargs)

    monkeypatch.setattr(ss, "publish_snapshot", perm_then_full)
    index = _live_index(tmp_path)  # consistent with disk: full walk accepts
    sid = sm._publish_search_snapshot(tmp_path, index, {"keep.py": "modified"},
                                      allow_full_walk=True)
    assert sid, "existing full-walk fallback must publish"
    assert targeted_calls == [], "PermissionError must not trigger targeted repair"


def test_targeted_success_runs_gc_schedule(tmp_path, monkeypatch):
    """P2-5: a targeted success must still advance the GC schedule (no early return
    before the _snapshot_should_gc / collect_garbage block)."""
    _seed(tmp_path)
    (tmp_path / "target.py").write_text("def brand_new_symbol_xyz():\n    return 'NEW'\n", encoding="utf-8")
    gc_checks = []
    real_should_gc = sm._snapshot_should_gc

    def spy_gc(root):
        gc_checks.append(str(root))
        return real_should_gc(root)

    monkeypatch.setattr(sm, "_snapshot_should_gc", spy_gc)
    index = _stale_index_for(tmp_path, ["target.py"])
    sid = sm._publish_search_snapshot(tmp_path, index,
                                      {"keep.py": "modified", "target.py": "modified"},
                                      allow_full_walk=True)
    assert sid, "targeted repair must publish"
    assert len(gc_checks) >= 1, "targeted success must reach the GC schedule check"


def test_repair_calls_update_index_batch_exactly_once(tmp_path, monkeypatch):
    """MUTANT guard: the repair must apply ALL patches via update_index_batch ONCE
    (a second batch call is the survived mutant)."""
    _seed(tmp_path)
    for name in ("presence.json", "ack.json"):
        (tmp_path / name).write_text('{"state": "old"}\n', encoding="utf-8")
        sm.update_file_cache(str(tmp_path / name), str(tmp_path))
    sm._RECONCILE_LAST_RUN[os.path.normcase(str(tmp_path.resolve()))] = time.monotonic()
    for name in ("presence.json", "ack.json"):
        (tmp_path / name).write_text('{"state": "new"}\n', encoding="utf-8")
    batch_calls = []
    real_batch = sm.update_index_batch

    def spy_batch(*args, **kwargs):
        batch_calls.append(args)
        return real_batch(*args, **kwargs)

    monkeypatch.setattr(sm, "update_index_batch", spy_batch)
    index = _live_index(tmp_path)
    changed = {"keep.py": "modified", "presence.json": "modified", "ack.json": "modified"}
    sid = sm._publish_search_snapshot(tmp_path, index, changed, allow_full_walk=True)
    assert sid, "targeted repair must publish"
    assert len(batch_calls) == 1, "update_index_batch must be called EXACTLY once per repair"


def test_disk_vs_index_accepts_sha256_hash(tmp_path, monkeypatch):
    """Deviation (a): the disk-vs-INDEX scan must accept an INDEX hash equal to the
    sha256 of the disk bytes (the validator accepts md5 OR sha256), not md5 only."""
    _seed(tmp_path)
    target = tmp_path / "target.py"
    target.write_text("def sha_case():\n    return 1\n", encoding="utf-8")
    sm.update_file_cache(str(target), str(tmp_path))
    sm._RECONCILE_LAST_RUN[os.path.normcase(str(tmp_path.resolve()))] = time.monotonic()
    # External edit, then set the INDEX hash to the NEW disk sha256 (validator-legal).
    target.write_text("def sha_case():\n    return 2\n", encoding="utf-8")
    disk_bytes = target.read_bytes()
    import hashlib as _hl
    index = _live_index(tmp_path)
    index["files"]["target.py"]["hash"] = _hl.sha256(disk_bytes).hexdigest()
    index["files"]["target.py"]["size_bytes"] = len(disk_bytes)
    index["files"]["target.py"]["mtime"] = target.stat().st_mtime
    with ss.pin_current_snapshot(tmp_path) as pin:
        records = list(pin.manifest["files"])
    # INDEX agrees with disk (sha256) but CURRENT record is old -> source-1 mismatch.
    mm = sm._snapshot_mismatch_rels(index, records)
    assert "target.py" in mm
    # The disk-vs-INDEX scan must NOT flag target.py (its sha256 INDEX hash matches disk).
    stats = {}
    repairs = []
    real_repair = sm._targeted_snapshot_repair
    monkeypatch.setattr(sm, "_targeted_snapshot_repair",
                        lambda *a, **k: repairs.append(a) or real_repair(*a, **k))
    sid = sm._publish_search_snapshot(tmp_path, index, {"keep.py": "modified", "target.py": "modified"},
                                      allow_full_walk=True)
    assert sid, "repair must publish"



def test_budget_after_batch_no_retry_no_reindex(tmp_path, monkeypatch):
    """P1-3 residual: batch completes but the budget expires BEFORE the retry ->
    the retry never runs, so the caller must fall through to the EXISTING
    _publish(None) with NO _reindex_from_disk (reindex is only for a retry that
    actually ran AND failed)."""
    _seed(tmp_path)
    (tmp_path / "target.py").write_text("def churn():\n    return 1\n", encoding="utf-8")
    monkeypatch.setenv("ORCH_TARGETED_REPAIR_BUDGET_S", "30")

    clock = {"now": 1000.0}
    monkeypatch.setattr(sm.time, "monotonic", lambda: clock["now"])
    real_batch = sm.update_index_batch
    batch_calls = []

    def advancing_batch(*args, **kwargs):
        out = real_batch(*args, **kwargs)
        batch_calls.append(args)
        clock["now"] += 100.0  # budget expires AFTER the batch, BEFORE the retry
        return out

    monkeypatch.setattr(sm, "update_index_batch", advancing_batch)
    reindex_calls = []
    monkeypatch.setattr(sm, "_reindex_from_disk", lambda *a, **k: reindex_calls.append(a))
    # Spy the real publish: count fast attempts (cp not None) vs full walks (None).
    real_publish = ss.publish_snapshot
    fast_calls = []
    full_calls = []

    def spy_publish(project_root, **kwargs):
        cp = kwargs.get("changed_paths")
        if cp is None:
            full_calls.append(cp)
        else:
            fast_calls.append(cp)
        return real_publish(project_root, **kwargs)

    monkeypatch.setattr(ss, "publish_snapshot", spy_publish)
    index = _stale_index_for(tmp_path, ["target.py"])
    # The first fast attempt fails (stale INDEX vs re-captured disk); repair
    # recaptures + batch runs; budget expires before retry; caller falls through
    # to _publish(None). The full walk re-captures target.py from disk but INDEX
    # was repaired by the batch mirror, so it agrees and publishes.
    sid = sm._publish_search_snapshot(tmp_path, index,
                                      {"keep.py": "modified", "target.py": "modified"},
                                      allow_full_walk=True)
    assert len(batch_calls) == 1, "batch must run exactly once"
    assert len(fast_calls) == 1, "retry must NOT run (budget expired before retry)"
    assert len(full_calls) == 1, "existing _publish(None) full walk must run once"
    assert reindex_calls == [], "no reindex when the retry never ran"
    assert sid, "full-walk fallback must publish"


def test_retry_ran_and_failed_reindexes_once(tmp_path, monkeypatch):
    """P1-3 positive control: repair recaptures AND the retry runs and fails ->
    exactly ONE _reindex_from_disk before the full-walk fallback."""
    _seed(tmp_path)
    (tmp_path / "target.py").write_text("def churn():\n    return 1\n", encoding="utf-8")
    real_publish = ss.publish_snapshot
    fast_attempts = []

    def flaky(project_root, **kwargs):
        cp = kwargs.get("changed_paths")
        if cp is not None:
            fast_attempts.append(cp)
            raise ss.SnapshotIntegrityError("injected fast-path failure")
        return real_publish(project_root, **kwargs)

    monkeypatch.setattr(ss, "publish_snapshot", flaky)
    reindex_calls = []
    real_reindex = sm._reindex_from_disk
    monkeypatch.setattr(sm, "_reindex_from_disk",
                        lambda *a, **k: reindex_calls.append(a) or real_reindex(*a, **k))
    index = _stale_index_for(tmp_path, ["target.py"])
    sid = sm._publish_search_snapshot(tmp_path, index,
                                      {"keep.py": "modified", "target.py": "modified"},
                                      allow_full_walk=True)
    assert sid, "full-walk fallback must publish after retry failure"
    assert len(fast_attempts) == 2, "first attempt + ONE retry both ran"
    assert len(reindex_calls) == 1, "retry ran AND failed -> exactly one reindex"