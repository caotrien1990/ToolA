"""TOOLA-50MUSE FIX 1 + F-A11 regression (2026-11-29).

WHY these tests exist (the defects they encode):

FIX 1 -- the room-watcher IPC family `_vm_room_v3.*.json` (ack.<seat> /
presence.<seat>) is runtime state churned by external writers every ~2s. While
it was indexed, a write to ANY other file re-opened the INDEX/manifest set
mismatch (fast publish re-captured newer IPC bytes against a stale INDEX
entry) -> targeted repair -> retry re-failed on the next churn -> retry_failed
-> O(repo) _reindex_from_disk on the write hot path (measured live on 50. MUSE:
project_walk 103-137s = 76-81% of the handler). ONE rule in `_skip_reason`
("runtime_ipc_not_source") must reach EVERY gate: build_index,
_reconcile_external_files, _reindex_from_disk, the publish include_file
lambdas and the targeted repair -- and pre-existing INDEX/manifest entries
must be dropped on the next reconcile/publish WITHOUT tripping the file-set
validator (search_snapshots._validate_index_against_records).

F-A11 -- the INDEX walks (_reindex_from_disk / _reconcile_external_files)
prune directories with `should_skip_dir_path` (name gate + pyvenv.cfg /
git-worktree content markers) while the publish walk pruned with the
name-only `should_skip_dir`. On the 41 folder that divergence recaptured 3
files under FIX_TOOLQ_1809/laya-preservation/ into the manifest while the
fresh INDEX excluded them -> file-set mismatch on EVERY full-walk publish.
Both gates must answer the SAME directory question (one predicate), with the
normal skip disclosure (no INDEX entry, no manifest record, no omission
ledger entry -- an ignored tree is a policy skip, not a failed capture).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import surgical_mapper as sm  # noqa: E402
from orchestrator import search_snapshots as ss  # noqa: E402
from orchestrator import skip_rules  # noqa: E402

IPC_NAMES = (
    "_vm_room_v3.ack.user.json",
    "_vm_room_v3.ack.vito.json",
    "_vm_room_v3.presence.muse.json",
    "_vm_room_v3.presence.user.json",
    "_vm_room_v3.presence.vito.json",
)


@pytest.fixture(autouse=True)
def _force_full(monkeypatch):
    # Synthetic tmp roots live under %TEMP%; opt into the full snapshot/INDEX
    # pipeline exactly like test_snapshot_targeted_reconcile does.
    monkeypatch.setenv("ORCH_RECONCILE_FORCE_FULL", "1")
    # Keep the per-write external reconcile throttle far away so each test
    # controls exactly when a reconcile runs.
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
    sm.generate_project_map(str(root))
    sm._RECONCILE_LAST_RUN[os.path.normcase(str(root.resolve()))] = time.monotonic()


def _live_index(root: Path) -> dict:
    return json.loads((root / ".orchestrator_cache" / "INDEX.json").read_text(encoding="utf-8"))


def _spy_publish(monkeypatch):
    calls = []
    real_publish = ss.publish_snapshot

    def spy(project_root, **kwargs):
        calls.append(kwargs.get("changed_paths"))
        return real_publish(project_root, **kwargs)

    monkeypatch.setattr(ss, "publish_snapshot", spy)
    return calls


def _spy_repair(monkeypatch):
    calls = []
    real_repair = sm._targeted_snapshot_repair

    def spy(*args, **kwargs):
        calls.append(True)
        return real_repair(*args, **kwargs)

    monkeypatch.setattr(sm, "_targeted_snapshot_repair", spy)
    return calls


def _spy_reindex(monkeypatch):
    calls = []
    real_reindex = sm._reindex_from_disk

    def spy(*args, **kwargs):
        calls.append(True)
        return real_reindex(*args, **kwargs)

    monkeypatch.setattr(sm, "_reindex_from_disk", spy)
    return calls


def _seed_ipc(root: Path, monkeypatch) -> None:
    """Seed PRE-FIX state: the IPC family WAS indexed AND published before the
    exclusion existed. Simulate that by disabling only the new rule while
    seeding (the real write_file_cache / update_index_incremental / publish
    paths still run), then restore the gate so the fix under test sees the
    legacy INDEX entries AND the legacy manifest records."""
    real_skip = sm._skip_reason

    def _pre_fix_skip(file_path, project_root=None):
        reason = real_skip(file_path, project_root)
        return None if reason == "runtime_ipc_not_source" else reason

    monkeypatch.setattr(sm, "_skip_reason", _pre_fix_skip)
    room = root / "museroom"
    room.mkdir(exist_ok=True)
    for name in IPC_NAMES:
        p = room / name
        p.write_text("{\"seq\": 1}\n", encoding="utf-8")
        meta = sm.write_file_cache(str(p), str(root))
        assert not meta.get("skipped"), "pre-fix seeding must index the IPC file"
        sm.update_index_incremental(root, meta)
    index = _live_index(root)
    sid = sm._publish_search_snapshot(root, index, None, allow_full_walk=True)
    assert sid, "pre-fix seeding must publish the IPC records"
    monkeypatch.setattr(sm, "_skip_reason", real_skip)
    sm._RECONCILE_LAST_RUN[os.path.normcase(str(root.resolve()))] = time.monotonic()


# ---------------------------------------------------------------------------
# FIX 1: the matcher itself (narrow, general, stable reason)
# ---------------------------------------------------------------------------

def test_ipc_family_matcher_is_narrow_and_general(tmp_path):
    room = tmp_path / "museroom"
    room.mkdir()
    for name in IPC_NAMES + ("_vm_room_v3.presence.futureseat.json",):
        f = room / name
        f.write_text("{}\n", encoding="utf-8")
        assert sm._skip_reason(f, tmp_path) == "runtime_ipc_not_source", name
        assert sm._should_scan_file(f, tmp_path) is False, name
    # Root unknown: the rule is name-based, it must still fire.
    assert sm._skip_reason(room / IPC_NAMES[0], None) == "runtime_ipc_not_source"
    # Case-sensitive prefix, exact .json suffix -- nothing else in the family.
    for name in ("_vm_room_v3.ack.user.jsonl",    # wrong suffix
                 "_vm_room_v3.ack.user.json.bak", # wrong suffix
                 "x_vm_room_v3.ack.user.json",    # wrong prefix
                 "_VM_ROOM_V3.ack.user.json"):    # case-sensitive
        f = room / name
        f.write_text("{}\n", encoding="utf-8")
        assert sm._skip_reason(f, tmp_path) != "runtime_ipc_not_source", name
    # An ordinary shallow config-shaped json beside the family stays scannable.
    keep = room / "room_config.json"
    keep.write_text("{}\n", encoding="utf-8")
    assert sm._should_scan_file(keep, tmp_path) is True


# ---------------------------------------------------------------------------
# FIX 1: churning IPC between INDEX capture and snapshot capture
# ---------------------------------------------------------------------------

def test_ipc_churn_between_index_and_snapshot_no_repair_no_reindex(tmp_path, monkeypatch):
    """The exact live defect shape: IPC entries sit in INDEX (captured pre-fix),
    the external watcher rewrites them, then a normal file write publishes.
    The fast publish must drop the IPC records via include_file, publish ONCE,
    and never enter targeted repair / retry_failed / _reindex_from_disk."""
    _seed(tmp_path)
    _seed_ipc(tmp_path, monkeypatch)
    index = _live_index(tmp_path)
    for name in IPC_NAMES:
        assert "museroom/" + name in index["files"], "precondition: IPC indexed"
    # External churn AFTER the INDEX capture.
    for i, name in enumerate(IPC_NAMES):
        (tmp_path / "museroom" / name).write_text(
            "{\"seq\": " + str(i + 2) + ", \"churn\": true}\n", encoding="utf-8")
    (tmp_path / "keep.py").write_text("def keep():\n    return 2\n", encoding="utf-8")
    meta = sm.write_file_cache(str(tmp_path / "keep.py"), str(tmp_path))
    index = sm.update_index_incremental(tmp_path, meta)

    publishes = _spy_publish(monkeypatch)
    repairs = _spy_repair(monkeypatch)
    reindexes = _spy_reindex(monkeypatch)
    # The write pipeline folds pending changes (and sweeps now-excluded INDEX
    # entries) before publishing -- exactly what _update_file_cache_locked does.
    changed_paths, index = sm._snapshot_pending_changes(
        tmp_path, index, {"keep.py": "modified"})
    for name in IPC_NAMES:
        assert changed_paths.get("museroom/" + name) == "removed", "migration sweep"
        assert "museroom/" + name not in index["files"], "IPC left the INDEX"
    sid = sm._publish_search_snapshot(tmp_path, index, changed_paths,
                                      allow_full_walk=True)
    assert sid, "the fast publish must succeed"
    assert len(publishes) == 1, "exactly ONE publish attempt, no retry/full walk"
    assert None not in publishes, "no full-walk fallback"
    assert publishes[0].get("keep.py") == "modified"
    # The only extra entries allowed are the legacy IPC removals (migration).
    assert set(publishes[0]) <= {"keep.py"} | {"museroom/" + n for n in IPC_NAMES}
    assert repairs == [], "no targeted repair"
    assert reindexes == [], "no _reindex_from_disk"
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
        for name in IPC_NAMES:
            assert "museroom/" + name not in paths, "IPC dropped from the manifest"
        assert "keep.py" in paths
        assert pin.read_bytes("keep.py") == (tmp_path / "keep.py").read_bytes()
        assert pin.manifest.get("index_authoritative") is True
        # The validator ran inside publish (no set-mismatch); the served INDEX
        # agrees with the manifest by construction.
        assert set(pin.read_index()["files"]) == paths


def test_ipc_churn_through_update_file_cache_hot_path(tmp_path, monkeypatch):
    """Acceptance (in-process museR shape): update_file_cache on a normal file
    while the IPC family churns completes with a snapshot id, no targeted
    repair, no reindex, and the IPC files never enter INDEX or manifest."""
    _seed(tmp_path)
    room = tmp_path / "museroom"
    room.mkdir()
    for name in IPC_NAMES:
        (room / name).write_text("{\"seq\": 1}\n", encoding="utf-8")
    repairs = _spy_repair(monkeypatch)
    reindexes = _spy_reindex(monkeypatch)
    publishes = _spy_publish(monkeypatch)
    for i, name in enumerate(IPC_NAMES):
        (room / name).write_text("{\"seq\": " + str(i + 2) + "}\n", encoding="utf-8")
    (tmp_path / "keep.py").write_text("def keep():\n    return 3\n", encoding="utf-8")
    meta = sm.update_file_cache(str(tmp_path / "keep.py"), str(tmp_path))
    assert meta.get("snapshot_id"), "write must publish a snapshot"
    assert repairs == [] and reindexes == []
    assert None not in publishes, "no full-walk fallback"
    index = _live_index(tmp_path)
    for name in IPC_NAMES:
        assert "museroom/" + name not in index["files"]
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
        for name in IPC_NAMES:
            assert "museroom/" + name not in paths
    # A direct capture attempt on an IPC file is a disclosed policy skip.
    skipped = sm.write_file_cache(str(room / IPC_NAMES[0]), str(tmp_path))
    assert skipped.get("skipped") is True
    assert skipped.get("reason") == "ignored_by_project_map_filter"


def test_legacy_ipc_entries_dropped_by_reconcile_and_reindex(tmp_path, monkeypatch):
    """Migration: entries captured BEFORE the fix leave INDEX AND manifest on
    the next external reconcile / full reindex, without a file-set mismatch."""
    _seed(tmp_path)
    _seed_ipc(tmp_path, monkeypatch)
    # _seed_ipc already published the IPC records under the pre-fix gate.
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
        assert all("museroom/" + n in paths for n in IPC_NAMES), "precondition: IPC in manifest"
    # Churn + external reconcile: the seen-set sweep must remove the IPC entries.
    for name in IPC_NAMES:
        (tmp_path / "museroom" / name).write_text("{\"seq\": 9}\n", encoding="utf-8")
    index = _live_index(tmp_path)
    changed = {}
    index = sm._reconcile_external_files(tmp_path, index, changed)
    for name in IPC_NAMES:
        rel = "museroom/" + name
        assert rel not in index["files"], "reconcile must drop the IPC INDEX entry"
        assert changed.get(rel) == "removed", "reconcile must declare the removal"
        assert not (tmp_path / ".orchestrator_cache" / (rel + ".json")).exists(), \
            "reconcile must remove the IPC sidecar"
    sid = sm._publish_search_snapshot(tmp_path, index, dict(changed), allow_full_walk=True)
    assert sid
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
        assert all("museroom/" + n not in paths for n in IPC_NAMES)
    # The authoritative every-50 refresh path agrees: no IPC sidecar survives.
    index2 = sm._reindex_from_disk(tmp_path)
    for name in IPC_NAMES:
        assert "museroom/" + name not in index2["files"]


# ---------------------------------------------------------------------------
# F-A11: ONE directory predicate across INDEX walks and the publish walk
# ---------------------------------------------------------------------------

def _make_marker_trees(root: Path) -> None:
    venv = root / "laya-preservation"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_text("home = C:/Python312\n", encoding="utf-8")
    (venv / "captured.py").write_text("V = 1\n", encoding="utf-8")
    (venv / "Lib").mkdir()
    (venv / "Lib" / "site.py").write_text("S = 1\n", encoding="utf-8")
    (venv / "notes.md").write_text("# notes\n", encoding="utf-8")
    # Not named _iso_campaign: that name is in SKIP_DIR_GLOBS, so the
    # name gate would skip it and the CONTENT-marker divergence could not show.
    wt = root / "linked_worktree_copy"
    wt.mkdir()
    (wt / ".git").write_text("gitdir: ../.git/worktrees/iso\n", encoding="utf-8")
    (wt / "wt_code.py").write_text("W = 1\n", encoding="utf-8")
    # Controls that must SURVIVE both gates.
    sub = root / "submodule_like"
    sub.mkdir()
    (sub / ".git").write_text("gitdir: ../.git/modules/sub\n", encoding="utf-8")
    (sub / "real_source.py").write_text("R = 1\n", encoding="utf-8")
    (root / "plain_dir").mkdir()
    (root / "plain_dir" / "plain.py").write_text("P = 1\n", encoding="utf-8")


def test_directory_gates_agree_on_content_markers(tmp_path):
    _make_marker_trees(tmp_path)
    marker_dirs = ("laya-preservation", "linked_worktree_copy")
    keep_dirs = ("submodule_like", "plain_dir")
    for name in marker_dirs:
        d = tmp_path / name
        assert skip_rules.should_skip_dir_path(d, tmp_path) is True, name
        # The publish walk now asks the SAME predicate on the candidate path.
        assert sm.should_skip_dir_path(d, tmp_path) is True, name
    for name in keep_dirs:
        d = tmp_path / name
        assert skip_rules.should_skip_dir_path(d, tmp_path) is False, name
        assert skip_rules.should_skip_dir(name, tmp_path) is False, name
    # The historical divergence, pinned: the name-only gate alone MISSES the
    # marker trees (this is exactly why F-A11 exists).
    for name in marker_dirs:
        assert skip_rules.should_skip_dir(name, tmp_path) is False, name


def test_full_walk_publish_excludes_marker_trees_like_index(tmp_path):
    """The 41-folder case: a fresh INDEX (authoritative reindex) excludes the
    pyvenv.cfg / worktree trees; the full-walk publish must exclude the SAME
    trees, so _validate_index_against_records sees equal sets (no mismatch)."""
    _make_marker_trees(tmp_path)
    index = sm._reindex_from_disk(tmp_path)
    for rel in ("laya-preservation/captured.py", "laya-preservation/Lib/site.py",
                "laya-preservation/notes.md", "linked_worktree_copy/wt_code.py"):
        assert rel not in index["files"], "INDEX walk must prune marker trees"
    for rel in ("submodule_like/real_source.py", "plain_dir/plain.py"):
        assert rel in index["files"], "controls must survive the INDEX walk"
    sid = sm._publish_search_snapshot(tmp_path, index, None, allow_full_walk=True)
    assert sid, "full-walk publish must NOT raise the file-set mismatch"
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
        assert paths == set(index["files"]), "manifest set == INDEX set"
        assert pin.manifest.get("index_authoritative") is True
        # Disclosure: a policy skip leaves NO omission-ledger entry (the tree
        # is ignored by rule, not a failed capture).
        assert not pin.manifest.get("snapshot_omitted_files")
        assert not index.get("snapshot_omitted_files")


def test_publish_default_gate_also_honors_markers(tmp_path):
    """Even a caller that passes NO skip_dir (the name-only default) must not
    recapture marker trees: the publish walk asks should_skip_dir_path on the
    real candidate path (one predicate for every publish walk, every depth)."""
    _make_marker_trees(tmp_path)
    sid = ss.publish_snapshot(tmp_path, include_file=lambda p: p.is_file(), index=None)
    assert sid
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
    assert "laya-preservation/captured.py" not in paths
    assert "linked_worktree_copy/wt_code.py" not in paths
    assert "submodule_like/real_source.py" in paths
    assert "plain_dir/plain.py" in paths


# ---------------------------------------------------------------------------
# ROUND 2 (xingchi3 blind audit + ClauLTN repro, 29/11/2026)
# ---------------------------------------------------------------------------

def _seed_legacy_ipc_sidecars(root: Path, monkeypatch) -> None:
    """Write IPC sidecars + INDEX entries WITHOUT publishing (no CURRENT).
    The new rule is disabled only while seeding, exactly like _seed_ipc."""
    real_skip = sm._skip_reason

    def _pre_fix_skip(file_path, project_root=None):
        reason = real_skip(file_path, project_root)
        return None if reason == "runtime_ipc_not_source" else reason

    monkeypatch.setattr(sm, "_skip_reason", _pre_fix_skip)
    room = root / "museroom"
    room.mkdir(exist_ok=True)
    for name in IPC_NAMES:
        p = room / name
        p.write_text("{\"seq\": 1}\n", encoding="utf-8")
        meta = sm.write_file_cache(str(p), str(root))
        assert not meta.get("skipped")
        sm.update_index_incremental(root, meta)
    monkeypatch.setattr(sm, "_skip_reason", real_skip)


def test_build_index_drops_legacy_ipc_sidecars(tmp_path, monkeypatch):
    """Defect 1 repro: build_index readmitted any valid sidecar without asking
    the scan gate. A legacy IPC sidecar must be dropped AND removed so it
    cannot ride back on the next rebuild; ensure_minimal_index inherits."""
    _seed(tmp_path)
    _seed_legacy_ipc_sidecars(tmp_path, monkeypatch)
    index = _live_index(tmp_path)
    assert all("museroom/" + n in index["files"] for n in IPC_NAMES), "precondition"
    rebuilt = sm.build_index(str(tmp_path))
    for name in IPC_NAMES:
        rel = "museroom/" + name
        assert rel not in rebuilt["files"], "build_index must not readmit IPC"
        assert not (tmp_path / ".orchestrator_cache" / (rel + ".json")).exists(), \
            "stale IPC sidecar must be removed"
    assert "keep.py" in rebuilt["files"], "control survives"
    # Second rebuild: nothing left to readmit.
    again = sm.build_index(str(tmp_path))
    assert all("museroom/" + n not in again["files"] for n in IPC_NAMES)
    # ensure_minimal_index delegates to build_index on a missing INDEX.
    (tmp_path / ".orchestrator_cache" / "INDEX.json").unlink()
    seeded = sm.ensure_minimal_index(str(tmp_path))
    assert seeded.get("ok") is True
    idx = _live_index(tmp_path)
    assert all("museroom/" + n not in idx["files"] for n in IPC_NAMES)


def test_no_current_migration_sweep_and_publish(tmp_path, monkeypatch):
    """Defect 2 repro: legacy IPC in INDEX and NO CURRENT. The exclusion sweep
    must run CURRENT-independently, and the first (full-walk) publish must see
    equal sets -- no SnapshotIntegrityError."""
    _seed(tmp_path)
    _seed_legacy_ipc_sidecars(tmp_path, monkeypatch)
    # Remove CURRENT so the pin raises SnapshotUnavailable.
    store = ss.snapshot_store_path(tmp_path)
    (store / "CURRENT").unlink()
    assert ss.current_snapshot_id(tmp_path) is None
    index = _live_index(tmp_path)
    assert all("museroom/" + n in index["files"] for n in IPC_NAMES), "precondition"
    changed_paths, index = sm._snapshot_pending_changes(
        tmp_path, index, {"keep.py": "modified"})
    for name in IPC_NAMES:
        rel = "museroom/" + name
        assert changed_paths.get(rel) == "removed", "sweep must run without CURRENT"
        assert rel not in index["files"]
        assert not (tmp_path / ".orchestrator_cache" / (rel + ".json")).exists()
    sid = sm._publish_search_snapshot(tmp_path, index, changed_paths,
                                      allow_full_walk=True)
    assert sid, "first publish after no-CURRENT migration must succeed"
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
        assert all("museroom/" + n not in paths for n in IPC_NAMES)
        assert set(pin.read_index()["files"]) == paths


def test_nested_marker_dir_pruned_by_publish(tmp_path):
    """Defect 3 repro A: a pyvenv.cfg marker NESTED below root. The publish
    walk must ask the path predicate on the REAL walk path (root/name missed
    it -> recapture -> file-set mismatch missing=[nested/...])."""
    nested = tmp_path / "nested" / "laya-preservation"
    nested.mkdir(parents=True)
    (nested / "pyvenv.cfg").write_text("home = C:/Python312\n", encoding="utf-8")
    (nested / "captured.py").write_text("V = 1\n", encoding="utf-8")
    (tmp_path / "nested" / "keep_nested.py").write_text("K = 1\n", encoding="utf-8")
    (tmp_path / "top.py").write_text("T = 1\n", encoding="utf-8")
    index = sm._reindex_from_disk(tmp_path)
    assert "nested/laya-preservation/captured.py" not in index["files"]
    assert "nested/keep_nested.py" in index["files"]
    sid = sm._publish_search_snapshot(tmp_path, index, None, allow_full_walk=True)
    assert sid, "nested marker must not reopen the file-set mismatch"
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
        assert paths == set(index["files"])
        assert "nested/laya-preservation/captured.py" not in paths
        assert "nested/keep_nested.py" in paths


def test_nested_plain_namesake_of_root_marker_survives(tmp_path):
    """Defect 3 repro B: marker dir at ROOT + a NESTED PLAIN dir sharing its
    basename. root/name judged the nested dir by the root marker and wrongly
    skipped it -> file-set mismatch extra=[nested/...]. The real-path gate
    keeps the nested plain tree."""
    root_marker = tmp_path / "laya-preservation"
    root_marker.mkdir()
    (root_marker / "pyvenv.cfg").write_text("home = C:/Python312\n", encoding="utf-8")
    (root_marker / "captured.py").write_text("V = 1\n", encoding="utf-8")
    nested_plain = tmp_path / "nested" / "laya-preservation"
    nested_plain.mkdir(parents=True)
    (nested_plain / "b.py").write_text("B = 1\n", encoding="utf-8")
    index = sm._reindex_from_disk(tmp_path)
    assert "laya-preservation/captured.py" not in index["files"]
    assert "nested/laya-preservation/b.py" in index["files"], "nested plain namesake is source"
    sid = sm._publish_search_snapshot(tmp_path, index, None, allow_full_walk=True)
    assert sid, "nested plain namesake must not be wrongly skipped"
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
        assert paths == set(index["files"])
        assert "nested/laya-preservation/b.py" in paths
        assert "laya-preservation/captured.py" not in paths
    # The default-gate path (no caller skip_dir) must agree at depth too.
    sid2 = ss.publish_snapshot(tmp_path, include_file=lambda p: p.is_file(), index=None)
    assert sid2
    with ss.pin_current_snapshot(tmp_path) as pin:
        paths = {r["path"] for r in pin.manifest["files"]}
    assert "nested/laya-preservation/b.py" in paths
    assert "laya-preservation/captured.py" not in paths


def _symlink_or_skip(target: Path, link: Path) -> None:
    """Symlink creation needs SeCreateSymbolicLinkPrivilege on Windows
    (WinError 1314 at Medium IL). Skip -- do not fail -- when unprivileged;
    the elevated runner ([A] run_project_test_script) exercises it for real."""
    try:
        os.symlink(target, link)
    except OSError as exc:
        pytest.skip(f"symlink unavailable in this context: {exc}")


def test_write_file_cache_symlink_alias_to_ipc_is_skipped(tmp_path):
    """Round-3 defect: a symlink alias with an innocent basename pointed at an
    IPC file passed the basename gate in write_file_cache, then _cache_path /
    analyze_file RESOLVED it to the canonical IPC path -- regenerating the IPC
    sidecar and returning un-skipped metadata under the canonical name. The
    gate must judge the canonical target, not the input spelling."""
    _seed(tmp_path)
    room = tmp_path / "museroom"
    room.mkdir()
    target = room / IPC_NAMES[0]
    target.write_text("{\"seq\": 1}\n", encoding="utf-8")
    alias = tmp_path / "innocent.json"
    _symlink_or_skip(target, alias)
    # Control: the alias spelling itself is NOT an IPC name (old gate passed it).
    assert sm._skip_reason(alias, tmp_path) is None
    meta = sm.write_file_cache(str(alias), str(tmp_path))
    assert meta.get("skipped") is True
    assert meta.get("reason") == "ignored_by_project_map_filter"
    assert meta.get("file") == "museroom/" + IPC_NAMES[0]
    # No sidecar may exist under the canonical IPC name.
    assert not sm._cache_path(str(tmp_path), str(target)).exists()


def test_update_file_cache_symlink_alias_never_readds_ipc(tmp_path):
    """Round-3 defect, hot path: update_file_cache(alias) must take the skipped
    branch on the CANONICAL target, so update_index_incremental gets removed=True
    and the IPC file never (re-)enters the INDEX or the manifest."""
    _seed(tmp_path)
    room = tmp_path / "museroom"
    room.mkdir()
    target = room / IPC_NAMES[0]
    target.write_text("{\"seq\": 1}\n", encoding="utf-8")
    alias = tmp_path / "innocent.json"
    _symlink_or_skip(target, alias)
    meta = sm.update_file_cache(str(alias), str(tmp_path))
    assert meta.get("skipped") is True
    index = _live_index(tmp_path)
    assert "museroom/" + IPC_NAMES[0] not in index["files"]
    assert "innocent.json" not in index["files"]
    assert not sm._cache_path(str(tmp_path), str(target)).exists()
    sid = meta.get("snapshot_id")
    if sid:
        with ss.pin_current_snapshot(tmp_path) as pin:
            paths = {r["path"] for r in pin.manifest["files"]}
            assert "museroom/" + IPC_NAMES[0] not in paths
            assert "innocent.json" not in paths
