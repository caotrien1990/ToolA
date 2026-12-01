import functools
import ast
import ctypes
import fnmatch
import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from orchestrator import search_snapshots
from orchestrator.text_lines import split_lines

try:
    from tree_sitter_languages import get_parser
    TREE_SITTER_AVAILABLE = True
except ImportError:
    TREE_SITTER_AVAILABLE = False

CACHE_DIR_NAME = ".orchestrator_cache"
INDEX_FILENAME = "INDEX.json"
PROJECT_CONTEXT_FILENAME = "PROJECT_CONTEXT.md"
MAP_SCHEMA_VERSION = 2
PRESERVED_CACHE_FILES = {
    "WORKFLOW_STATE.json",
    "BACKUP_MANIFEST.json",
    "CA_SESSION_BOOTSTRAP.md",
    "ui_log.jsonl",
    "mutation_token.txt",
    "orchestrator.lock",
}
# TT-A-04 (2026-08-10): ALL SQLite artifacts under .orchestrator_cache must be
# preserved deterministically. The previous explicit list covered sessions.db
# and graph.db but not their -wal/-shm/-journal sidecars, and not
# durable_audit.db / missions.db at all. refresh_project_map then tried to
# unlink a WAL-mode SQLite file that the orchestrator process holds open,
# which fails on Windows with WinError 32 (sharing violation) and bubbles up
# as AUTO_REFRESH_FAILED from query_index(auto_refresh=true). Pattern-based
# matching is the correct boundary: any file whose name ends in .db,
# .db-wal, .db-shm, or .db-journal is a runtime SQLite artifact, not a cache
# artifact safe to delete.
SQLITE_CACHE_SUFFIXES = (".db", ".db-wal", ".db-shm", ".db-journal")
PRESERVED_CACHE_DIRS = {"search_snapshots"}
# W1 2026-08-19: SKIP_DIRS / DOT_DIRS_SEARCHABLE / should_skip_dir moved to the
# leaf module orchestrator.skip_rules so search_snapshots can import them without
# importing this module back (that was cycle #2). Re-exported by identity here:
# surgical_mapper.SKIP_DIRS IS orchestrator.skip_rules.SKIP_DIRS, so CAN-042 holds.
from orchestrator.skip_rules import (  # noqa: E402
    DOT_DIRS_SEARCHABLE,
    SKIP_DIRS,
    SKIP_DIR_GLOBS,
    ignored_directory_name,
    load_project_ignore,
    name_matches_ignore,
    should_skip_dir,  # noqa: F401  (public re-export; CAN-042 consumers import it from here)
    should_skip_dir_path,
)


SKIP_FILE_GLOBS = {
    "*.bak", "*.log", "*.tmp", "*.temp", "*.rar", "*.zip", "*.7z", "*.lnk",
    "*.pyc", "*.pyo", ".DS_Store", "Thumbs.db",
    # 2026-08-13: transient runtime state — never index. On an active repo (e.g. ToolQ) a
    # runner recreates locks/*.running/*.lease between the cache scan and the snapshot walk,
    # so an indexed one races out of the walk and generate_project_map died with
    # "INDEX/manifest file set mismatch". Skipping them in BOTH scan + walk keeps the sets
    # consistent and the full build resilient on live repos.
    "*.running", "*runlock*", "*.lease", "*.pid",
    "analyze_functions_classes*.py", "clean_venv.py", "find_junk.py",
    "inspect_index_json.py", "remove_venv_keys.py", "report_index.py",
    "scan_full_project.py", "claudecode.html", "find_8082.py",
    "inspect_orchestrator.py", "restart_orchestrator.py", "temp_*.py",
    "analysis_output.txt", "summary*.txt", "scan_result*.txt",
    "structure_output.txt", "PROJECT_MAP.md", "PROJECT_CONTEXT.md", "unicode_test.txt", "test_*_output.txt",
    "test_structure.txt", "test_mcp.bat",
    "*proxy*.py", "*proxy*.ps1", "*proxy*.bat", "ollama_executor.py",
    ".gemini_proxy_state.json", ".gpt_config.json", ".deepseek_config.json",
}
SECRET_FILE_GLOBS = {
    "*apikey*", "*api_key*", "*secret*", "*access_token*", "*refresh_token*",
    "*auth_token*", "token.*", "*.pem", "*.key",
    ".env", ".env.*",
}
SUPPORTED_EXTENSIONS = {
    '.py', '.js', '.jsx', '.ts', '.tsx', '.css', '.sql', '.sh', '.json', '.cfg', '.ini', '.txt',
    '.yaml', '.yml', '.md', '.toml', '.xml', '.lock',
    '.bat', '.cmd', '.ps1', '.html', '.reg'
}
ENTRYPOINT_FILES = {"main.py", "app.py", "index.js", "server.js"}
IMPORTANT_FILENAMES = {
    "readme.md", "agent_workflow.md", "requirements.txt", "package.json",
    "pyproject.toml", "orchestrator_server.py", "code_tools.py",
    "surgical_mapper.py", "orchestrator_ui.py",
}


def _cache_path_is_preserved(relative: str) -> bool:
    normalized = str(relative).replace("\\", "/").strip("/")
    if normalized in PRESERVED_CACHE_FILES:
        return True
    # TT-A-04: any SQLite runtime artifact (any depth) is preserved. Check the
    # basename so a .db file inside a subdirectory is still caught.
    basename = normalized.rsplit("/", 1)[-1]
    if basename.lower().endswith(SQLITE_CACHE_SUFFIXES):
        return True
    # Same reasoning, same bug, one layer up: PRESERVED_CACHE_FILES was written
    # when every session artifact sat FLAT in .orchestrator_cache. Per-caller
    # scoping moved them to sessions/<label>-<digest>/, so the exact-match check
    # above stopped seeing them and _reindex_from_disk deleted the bootstrap of
    # every live CA session on each full refresh. (WORKFLOW_STATE.json survived
    # only by accident, via the "stripped stem has no extension left" rule in the
    # prune loop -- an accident, not a guarantee.) Matching the basename at any
    # depth restores the intent: these names ARE the runtime artifacts wherever
    # they live. This does NOT weaken the A02/A30 pact -- write_backups.jsonl and
    # .write_backups.seeded are deliberately absent from PRESERVED_CACHE_FILES and
    # stay wiped together (see orchestrator/tools/write/core.py).
    if basename in PRESERVED_CACHE_FILES:
        return True
    # An IN-FLIGHT atomic write is preserved, whatever it is a write of.
    #
    # Third layer of the same bug. The basename rule above saves the FINAL file,
    # but _atomic_write_bytes writes ".<name>.<random>.tmp" beside it and only then
    # os.replace()s it into place, so a prune landing in that window deletes a file
    # the writer is still holding a path to. Measured: a reindex with an in-flight
    # ".CA_SESSION_BOOTSTRAP.md._t2t247a.tmp" present left the final file alone and
    # deleted the temp -- which is how the concurrent prepare_ca_session test failed
    # with FileNotFoundError on the PermissionError fallback path, where the temp is
    # read back rather than renamed.
    #
    # Matched on the temp SHAPE, not on the wrapped name, so this covers every
    # _atomic_write_* caller rather than only the session artifacts that exposed it.
    # Safe for the prune's real job: these names have no source counterpart to
    # reconcile, they are never sidecars, and an abandoned one is cleaned up by the
    # writer's own finally block, not by this loop.
    if basename.startswith(".") and basename.endswith(".tmp"):
        return True
    return any(
        normalized == directory or normalized.startswith(directory + "/")
        for directory in PRESERVED_CACHE_DIRS
    )


def _iter_cache_json_files(cache_root: Path):
    for walk_root, dirs, files in os.walk(cache_root):
        dirs[:] = sorted(
            directory
            for directory in dirs
            if directory not in PRESERVED_CACHE_DIRS
        )
        for filename in sorted(files):
            if filename.lower().endswith(".json"):
                yield Path(walk_root) / filename


def _is_sidecar_rel(rel: str) -> bool:
    """True when a cache-relative path is shaped like a per-file sidecar.

    Sidecars are named "<source-rel-with-extension>.json" and every scanned
    source has an extension (SUPPORTED_EXTENSIONS has no empty entry), so a
    stripped name with no extension left (INDEX.json, flag_*.json) is cache
    infrastructure. The reindex prune and build_index both ask this; F19 was
    the two answering it apart.
    """
    stem = rel[: -len(".json")] if rel.endswith(".json") else rel
    return "." in stem.rsplit("/", 1)[-1]


def _write_index_atomic(project_root: Path, index: dict) -> None:
    index_path = project_root / CACHE_DIR_NAME / INDEX_FILENAME
    payload = (json.dumps(index, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    search_snapshots._atomic_write(index_path, payload)


def _publish_snapshot_deadline_seconds() -> float:
    """Wall-clock budget for ONE write-path snapshot publication.

    Mirrors code_tools._query_index_deadline_seconds (env-tunable, same
    parse/clamp shape). This guards the WRITE path: update_file_cache ->
    _publish_search_snapshot -> publish_snapshot, which walks/verifies the
    project's snapshot store. Without a deadline a mislocated or pathologically
    large store (e.g. a 4.3 GB junk store that a bad root inference points at)
    makes _load_manifest re-hash every blob forever and hangs the whole write.

    Default is deliberately GENEROUS (180s): this is a real-repo write path and
    a legitimate first-publish / full-walk on a large repo can take tens of
    seconds. The deadline is ONLY a hang-stop, never a throttle on valid work —
    it must be far above any healthy publish, small enough to fail loud instead
    of blocking indefinitely. Tune via ORCHESTRATOR_SNAPSHOT_PUBLISH_DEADLINE_SEC.
    """
    try:
        return max(5.0, float(os.environ.get("ORCHESTRATOR_SNAPSHOT_PUBLISH_DEADLINE_SEC", "180") or 180))
    except Exception:
        return 180.0


def _clear_current_snapshot_best_effort(project_root: Path) -> None:
    """Best-effort CURRENT-pointer clear for the no-full-walk write path.

    Called only when _publish_search_snapshot's fast path failed AND
    allow_full_walk=False (TOOLA-AHEALTHHUNG-R1: never an O(repo) walk on the
    first write that seeded INDEX). The prior CURRENT snapshot then predates
    this write; serving it is the one outcome that must never happen, so drop
    the pointer and let the next search_code republish from disk. A failure
    here (e.g. a read lease holding the pointer) must not fail the write:
    the file is on disk and in INDEX either way.
    """
    try:
        pointer = search_snapshots.snapshot_store_path(project_root) / search_snapshots.CURRENT_FILENAME
        pointer.unlink(missing_ok=True)
    except OSError as exc:
        logging.warning("_clear_current_snapshot_best_effort: %s", exc)

def _targeted_repair_caps() -> tuple[int, int, float]:
    """Bounds for ONE targeted snapshot repair (design d, TOOLA slow-write fix).

    The repair recaptures ONLY the files whose INDEX entry disagrees with the
    CURRENT manifest records. A small mismatch set (a few externally-changed
    volatile files) is cheap to repair and retry; a large one means the snapshot
    is broadly incompatible, and the EXISTING loud full-walk/fail policy is the
    right answer. Env-tunable, same parse/clamp shape as the publish deadline:
    ORCH_TARGETED_REPAIR_MAX_FILES (default 64), ORCH_TARGETED_REPAIR_MAX_BYTES
    (default 8 MiB of on-disk bytes to recapture), ORCH_TARGETED_REPAIR_BUDGET_S
    (default 15 s wall clock for pin + mismatch scan + recapture). A non-positive
    cap DISABLES targeted repair entirely (fall through to the existing policy).
    """
    try:
        max_files = int(float(os.environ.get("ORCH_TARGETED_REPAIR_MAX_FILES", "64") or 64))
    except (TypeError, ValueError):
        max_files = 64
    try:
        max_bytes = int(float(os.environ.get("ORCH_TARGETED_REPAIR_MAX_BYTES", str(8 * 1024 * 1024)) or 8 * 1024 * 1024))
    except (TypeError, ValueError):
        max_bytes = 8 * 1024 * 1024
    try:
        budget_s = float(os.environ.get("ORCH_TARGETED_REPAIR_BUDGET_S", "15") or 15)
    except (TypeError, ValueError):
        budget_s = 15.0
    return max_files, max_bytes, budget_s


def _snapshot_mismatch_rels(index: dict, records: list) -> set:
    """INDEX vs CURRENT-manifest disagreement (source 1 of the mismatch set).

    SAME semantics as search_snapshots._validate_index_against_records
    (:368-410): normalized file-set equality, INDEX hash in {index_hash, sha256},
    size equality, mtime within 1e-6. Pure comparison of the two data structures
    — NO disk reads, NO exception-text parsing. A structurally invalid
    record/entry marks its path mismatched so the repair recaptures it from disk
    instead of guessing. The disk-vs-INDEX scan of declared changed_paths
    (source 2, the volatile-file defect) is done separately under the repair
    caps so a beyond-cap set never triggers O(bytes) hashing.
    """
    mismatch: set = set()
    index_files = index.get("files")
    if not isinstance(index_files, dict):
        index_files = {}
    record_map: dict = {}
    for record in records:
        try:
            rel = search_snapshots._normalize_relative_path(str(record.get("path") or ""))
        except Exception:
            continue
        key = rel.casefold()
        if key in record_map:
            # Duplicate/colliding manifest path: the validator raises
            # SnapshotPathCollision, which targeted repair cannot fix.
            mismatch.add(rel)
            continue
        record_map[key] = (rel, record)
    index_map: dict = {}
    for raw_rel, info in index_files.items():
        try:
            rel = search_snapshots._normalize_relative_path(str(raw_rel))
        except Exception:
            continue
        key = rel.casefold()
        if key in index_map:
            mismatch.add(rel)
            continue
        index_map[key] = (rel, info)
    for key in set(index_map) ^ set(record_map):
        rel = (index_map.get(key) or record_map.get(key))[0]
        mismatch.add(rel)
    for key in set(index_map) & set(record_map):
        rel, info = index_map[key]
        _, record = record_map[key]
        if not isinstance(info, dict):
            mismatch.add(rel)
            continue
        try:
            indexed_hash = str(info.get("hash") or "")
            accepted = {record["index_hash"], record["sha256"]}
            size_ok = int(info["size_bytes"]) == int(record["size"])
            mtime_ok = abs(float(info["mtime"]) - float(record["mtime"])) <= 1e-6
        except (KeyError, TypeError, ValueError):
            mismatch.add(rel)
            continue
        if indexed_hash not in accepted or not size_ok or not mtime_ok:
            mismatch.add(rel)
    return mismatch


def _file_content_hashes(path: Path) -> tuple:
    """(md5, sha256) of a file's bytes in ONE read. The publish validator accepts
    an INDEX hash equal to EITHER the md5 (index_hash) or the sha256 of the
    captured bytes, so a disk-vs-INDEX comparison must accept both too."""
    md5 = hashlib.md5()
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            md5.update(chunk)
            sha.update(chunk)
    return md5.hexdigest(), sha.hexdigest()


def _targeted_snapshot_repair(project_root: Path, index: dict, changed_paths: dict,
                              publish, watchdog=None, stats: dict | None = None) -> str | None:
    """Bounded targeted reconcile after a fast-path SnapshotIntegrityError.

    Design d (TOOLA slow-write fix, 2026-11-29): the fast publish reuses prior
    manifest records for every file except changed_paths, so a FEW externally
    rewritten (volatile) files make the validator raise and the old fallback
    _publish(None) full walk re-fails on churn (O(repo), 8-36 s measured live).
    The mismatch set is computed from data (never exception text): INDEX vs the
    CURRENT manifest (same semantics as _validate_index_against_records) PLUS
    declared changed paths whose disk bytes disagree with their INDEX entry.
    Within the caps each mismatched path is recaptured (exists+scannable ->
    write_file_cache; absent/ignored -> remove_file_cache; a FAILED capture of a
    still-present file is QUARANTINED into snapshot_omitted_files with its reason
    via _index_apply_patch, never silently dropped), ALL patches are applied via
    update_index_batch ONCE, the repaired paths are added to changed_paths, and
    the fast publish is retried ONCE. Returns the new snapshot_id on success;
    None means "not repaired" and the caller runs the EXISTING full-walk /
    clear-CURRENT / re-raise policy. `stats["recaptured"]` is set True ONLY when
    the batch actually ran, so the caller can distinguish a real repair+retry
    failure from a beyond-cap / cap-disabled refusal. Never a silent success.
    SnapshotDeadlineExceeded propagates (fail loud, never repaired here). The
    every-50 full refresh and the periodic external reconcile stay the
    authoritative backstop; this helper never replaces them.

    Bounding (P1-2): the file cap is checked BEFORE any disk hashing; the byte
    cap is computed from stat() sizes BEFORE any recapture or content hash; the
    wall-clock budget is checked after each capture, before the batch and before
    the retry (write_file_cache takes no deadline parameter).
    """
    max_files, max_bytes, budget_s = _targeted_repair_caps()
    if max_files <= 0 or max_bytes <= 0 or budget_s <= 0:
        return None
    budget_end = time.monotonic() + budget_s
    try:
        # Same CURRENT read as _snapshot_pending_changes: pin under a bounded
        # deadline, records keyed by relative path. No CURRENT -> no repair.
        with search_snapshots.pin_current_snapshot(
                project_root, deadline_at=min(budget_end, time.monotonic() + _publish_snapshot_deadline_seconds())) as pin:
            records = list(pin.manifest.get("files") or [])
    except search_snapshots.SnapshotDeadlineExceeded:
        raise
    except Exception as exc:
        logging.warning("targeted snapshot repair: CURRENT unavailable for %s: %s", project_root, exc)
        return None
    root = Path(project_root).resolve()
    index_files = index.get("files") if isinstance(index.get("files"), dict) else {}
    mismatch = _snapshot_mismatch_rels(index, records)
    # File cap BEFORE any disk hashing of declared changed paths (source 2).
    if len(mismatch) > max_files:
        logging.warning(
            "targeted snapshot repair: mismatch set %d files exceeds cap %d for %s; falling through to full-walk/fail policy",
            len(mismatch), max_files, project_root)
        return None
    # Source 2: declared changed paths whose DISK bytes disagree with their INDEX
    # entry. stat-only first (size/mtime); content hashing is deferred until the
    # file AND byte caps have been checked, so a beyond-cap set never reads bytes.
    hash_candidates: list = []
    for raw_rel in changed_paths:
        try:
            rel = search_snapshots._normalize_relative_path(str(raw_rel))
        except Exception:
            continue
        if rel in mismatch:
            continue
        info = index_files.get(raw_rel)
        if not isinstance(info, dict):
            info = index_files.get(rel)
        path = root / rel
        try:
            present = path.is_file() and not path.is_symlink() and _should_scan_file(path, root)
        except OSError:
            present = False
        if not present:
            # Absent/ignored: a removal recapture reconciles it; only flag when
            # INDEX still carries an entry (otherwise nothing to repair).
            if isinstance(info, dict):
                mismatch.add(rel)
            continue
        if not isinstance(info, dict):
            mismatch.add(rel)
            continue
        try:
            stat = path.stat()
            stat_stale = (
                int(info.get("size_bytes") or -1) != stat.st_size
                or abs(float(info.get("mtime") or 0) - stat.st_mtime) > 1e-6
            )
        except (OSError, TypeError, ValueError):
            stat_stale = True
        if stat_stale:
            mismatch.add(rel)
        else:
            # size+mtime agree with INDEX; only a content hash can reveal a
            # same-stat rewrite. Defer the read until the caps are checked.
            hash_candidates.append((rel, path, info))
    if len(mismatch) + len(hash_candidates) > max_files:
        logging.warning(
            "targeted snapshot repair: mismatch set %d files exceeds cap %d for %s; falling through to full-walk/fail policy",
            len(mismatch) + len(hash_candidates), max_files, project_root)
        return None
    # Byte cap from stat() sizes BEFORE any recapture or content hash.
    total_bytes = 0
    sized: list = []
    for rel in sorted(mismatch):
        path = root / rel
        try:
            if path.is_file() and not path.is_symlink() and _should_scan_file(path, root):
                size = path.stat().st_size
            else:
                size = 0
        except OSError:
            size = 0
        total_bytes += size
        sized.append((rel, path, size))
    for rel, path, _info in hash_candidates:
        try:
            total_bytes += path.stat().st_size
        except OSError:
            pass
    if total_bytes > max_bytes:
        logging.warning(
            "targeted snapshot repair: mismatch set %d bytes exceeds cap %d for %s; falling through to full-walk/fail policy",
            total_bytes, max_bytes, project_root)
        return None
    # Now (and only now) hash the deferred candidates; accept md5 OR sha256 like
    # the validator does.
    for rel, path, info in hash_candidates:
        if time.monotonic() > budget_end:
            logging.warning(
                "targeted snapshot repair: wall-clock budget %.1fs exhausted for %s during mismatch scan; falling through",
                budget_s, project_root)
            return None
        try:
            disk_md5, disk_sha256 = _file_content_hashes(path)
            stale = str(info.get("hash") or "") not in {disk_md5, disk_sha256}
        except (OSError, TypeError, ValueError):
            stale = True
        if stale:
            mismatch.add(rel)
            sized.append((rel, path, path.stat().st_size if path.exists() else 0))
    if not mismatch:
        # The validator rejected something this comparison cannot express
        # (e.g. a non-files INDEX shape); nothing bounded to repair.
        logging.warning("targeted snapshot repair: empty mismatch set for %s; falling through", project_root)
        return None
    pending_updates: list = []
    repaired: list = []
    removed: list = []
    quarantined: list = []
    try:
        for rel, path, _size in sized:
            if time.monotonic() > budget_end:
                logging.warning(
                    "targeted snapshot repair: wall-clock budget %.1fs exhausted for %s after %d/%d files; falling through",
                    budget_s, project_root, len(repaired) + len(removed) + len(quarantined), len(sized))
                return None
            if watchdog:
                watchdog.checkpoint("targeted_snapshot_repair")
            try:
                scannable = (path.exists() and not path.is_symlink()
                             and _should_scan_file(path, root))
            except OSError:
                scannable = False
            if scannable:
                metadata = write_file_cache(str(path), str(root))
                failed = bool(metadata.get("error") or not metadata.get("hash"))
                if failed:
                    # P1-1: the source STILL EXISTS but its capture failed. Keep
                    # the error sidecar and QUARANTINE it (removed=False lets
                    # _index_apply_patch record snapshot_omitted_files with the
                    # reason, exactly like build_index). The fast publish drops
                    # the record via changed_paths="removed" + the omission filter;
                    # the file is disclosed as omitted, never silently lost.
                    pending_updates.append((metadata, False))
                    quarantined.append(rel)
                    changed_paths[rel] = "removed"
                else:
                    pending_updates.append((metadata, False))
                    repaired.append(rel)
                    changed_paths[rel] = "modified"
            else:
                # Truly absent/ignored: remove the cache entry and the record.
                remove_file_cache(str(path), str(root))
                pending_updates.append(({"file": rel}, True))
                removed.append(rel)
                changed_paths[rel] = "removed"
            if time.monotonic() > budget_end:
                logging.warning(
                    "targeted snapshot repair: wall-clock budget %.1fs exhausted for %s after capture; falling through",
                    budget_s, project_root)
                return None
        if pending_updates:
            if time.monotonic() > budget_end:
                logging.warning(
                    "targeted snapshot repair: wall-clock budget %.1fs exhausted for %s before batch; falling through",
                    budget_s, project_root)
                return None
            # ONE batch INDEX update for the whole repair (O(N+M), not N rewrites).
            # update_index_batch loads INDEX.json from disk, applies the patches
            # and writes it back; it does NOT mutate the caller's in-memory dict.
            # The retry publish closes over THAT dict, so mirror the repaired
            # entries into it (same _index_apply_patch the batch uses) — otherwise
            # the retry re-validates the OLD stale hashes and fails again.
            updated = update_index_batch(root, pending_updates)
            for cache_data, was_removed in pending_updates:
                _index_apply_patch(index, cache_data, was_removed)
            index["generated_at"] = updated.get("generated_at")
            if stats is not None:
                stats["recaptured"] = True
    except search_snapshots.SnapshotDeadlineExceeded:
        raise
    except Exception as exc:
        logging.warning("targeted snapshot repair: recapture failed for %s: %s; falling through", project_root, exc)
        return None
    logging.info(
        "targeted snapshot repair: recaptured %d, removed %d, quarantined %d, residue %d for %s; retrying fast publish once",
        len(repaired), len(removed), len(quarantined),
        len(mismatch) - len(repaired) - len(removed) - len(quarantined), project_root)
    if time.monotonic() > budget_end:
        logging.warning(
            "targeted snapshot repair: wall-clock budget %.1fs exhausted for %s before retry; falling through",
            budget_s, project_root)
        return None
    if stats is not None:
        stats["retry_attempted"] = True
    try:
        snapshot_id = publish(changed_paths)
    except search_snapshots.SnapshotDeadlineExceeded:
        raise
    except Exception as exc:
        if stats is not None:
            stats["retry_failed"] = True
        logging.warning(
            "targeted snapshot repair: retry publish still failed for %s (%s); falling through to full-walk/fail policy",
            project_root, exc)
        return None
    return snapshot_id

def _publish_search_snapshot(project_root: Path, index: dict, changed_paths: dict | None = None,
                             allow_full_walk: bool = True, watchdog=None) -> str:
    # Each attempt gets its OWN fresh budget window (a wall-clock deadline
    # computed at call time), so the authoritative full-walk fallback below is
    # NOT starved by whatever the fast path already spent. Sharing one deadline
    # would mean a fast path that burned the budget then re-enters _publish(None)
    # with an already-expired deadline and fails instantly — defeating the
    # self-heal. Separate windows keep both attempts individually bounded.
    def _publish(cp):
        deadline_at = None if watchdog is not None else time.monotonic() + _publish_snapshot_deadline_seconds()
        # R82: bind project_root so the snapshot walk applies the SAME data-JSON rule
        # as the index scan. An unbound _should_scan_file would judge depth as unknown,
        # keep deep data .json files, and reopen the INDEX/manifest set mismatch.
        return search_snapshots.publish_snapshot(
            project_root,
            # Full walks (including fallback/periodic refresh) must honor the
            # same omissions as incremental publication and its authoritative INDEX.
            include_file=lambda path: (
                _should_scan_file(path, project_root)
                and _rel_path(str(path), str(project_root))
                not in index.get("snapshot_omitted_files", {})),
            # B027: bind the root for the SAME reason R82 bound it above. The
            # snapshot walk and the index scan must agree on which directories
            # exist, or a project that ignores a tree gets it dropped from one
            # walk and kept in the other -- which is the INDEX/manifest set
            # mismatch that _validate_index_against_records raises on.
            # F-A11 (TOOLA 2026-11-29 round 2): the publish walk itself asks
            # should_skip_dir_path on the REAL candidate path (the predicate the
            # INDEX walks prune with); skip_dir here is only the name-only
            # overlay, so a root/name rebind can no longer judge a NESTED dir
            # by a root-level namesake.
            skip_dir=functools.partial(should_skip_dir, project_root=project_root),
            index=index,
            changed_paths=cp,
            deadline_at=deadline_at,
            watchdog=watchdog,
        )
    repair_attempted = False
    try:
        snapshot_id = _publish(changed_paths)
    except search_snapshots.SnapshotDeadlineExceeded:
        # Fail loud (7-RULE #7): a deadline hit on the write path means the
        # snapshot store is unhealthy (e.g. mislocated/oversized) — never silently
        # fall through to a full walk, which would just hit the same wall again.
        raise
    except Exception as exc:
        # The walk-avoidance fast path is only valid when the prior snapshot is compatible
        # with `index` (same file set/filter). If it is not, the validators raised before
        # commit — fall back to an authoritative full walk (self-healing, never mis-publishes).
        # Deadline exceptions are handled above and must NOT reach here.
        #
        # TOOLA-SLOW-WRITE-FIX (design d, 2026-11-29): ONLY a SnapshotIntegrityError
        # (the validator rejection) with a changed_paths fast attempt and a CURRENT
        # manifest present enters targeted repair. Other exceptions (PermissionError,
        # OSError, ...) keep the EXISTING fallback unchanged. The mismatch is usually
        # a FEW externally-changed (volatile) files whose disk bytes are newer than
        # both INDEX and the reused manifest records. Repair ONLY those files
        # (O(mismatch), bounded) and retry the fast publish ONCE before the O(repo)
        # full walk below, which re-fails on churn. Beyond the cap, or when the retry
        # still fails, the EXISTING loud policy runs unchanged. changed_paths is None
        # (authoritative full walk / periodic refresh) never enters targeted repair.
        if isinstance(exc, search_snapshots.SnapshotIntegrityError) and isinstance(changed_paths, dict):
            # stats distinguishes "retry actually ran AND failed" (retry_failed)
            # from "batch ran but retry never ran" (budget exhausted before retry)
            # and "beyond-cap / cap-disabled / no CURRENT" (no recapture). ONLY a
            # real retry failure may refresh INDEX before the full-walk fallback.
            repair_stats: dict = {}
            repaired_id = _targeted_snapshot_repair(
                project_root, index, changed_paths, _publish,
                watchdog=watchdog, stats=repair_stats)
            retry_failed = repair_stats.get("retry_failed") is True
            if repaired_id is not None:
                # Targeted success joins the SAME GC schedule as a normal publish
                # (no early return before the GC block below).
                snapshot_id = repaired_id
            elif retry_failed and allow_full_walk:
                # The repair recaptured the mismatched files into INDEX AND the
                # retry publish ran and failed (residual churn). The authoritative
                # full walk re-captures every file; refresh INDEX from disk FIRST
                # so the walk agrees with the re-captured content by construction
                # (the A30 invariant). Beyond-cap / cap-disabled / budget-exhausted-
                # before-retry never reach this branch.
                index = _reindex_from_disk(Path(project_root).resolve(), watchdog=watchdog)
                snapshot_id = _publish(None)
            elif not allow_full_walk:
                # P13 / TOOLA-AHEALTHHUNG-R1: no full-walk self-heal here; clear
                # CURRENT best-effort so the next search republishes from disk.
                _clear_current_snapshot_best_effort(project_root)
                snapshot_id = ""
            else:
                # Beyond-cap / cap-disabled / no CURRENT / batch-ran-but-retry-never-
                # ran: the EXISTING loud full-walk fallback, UNCHANGED (no reindex —
                # HEAD behavior).
                snapshot_id = _publish(None)
        else:
            # Non-integrity exception (PermissionError, OSError, ...) OR the
            # authoritative full-walk path (changed_paths is None): EXISTING
            # behavior, no targeted repair.
            #
            # TOOLA-AHEALTHHUNG-R1: a first write to a project with no prior snapshot
            # (or a write whose INDEX was just seeded) used to fall through to
            # _publish(None) with a 180s deadline. That O(repo) walk ran inside
            # write_new_file ON the asyncio loop and made /health miss 5 polls
            # (~150s) -> auto_heal livez_ok_health_hung killed the process mid-write.
            # Skip the full walk on that path; generate_project_map still walks.
            if changed_paths is None:
                raise
            if not allow_full_walk:
                # P13: the publish failed and the full-walk self-heal is disabled
                # here (TOOLA-AHEALTHHUNG-R1). Leaving CURRENT pointing at the
                # pre-write snapshot would make the next search_code silently serve
                # the stale tree. Clearing CURRENT is O(1) (no repo walk): the next
                # search republishes from disk itself.
                _clear_current_snapshot_best_effort(project_root)
                snapshot_id = ""
            else:
                snapshot_id = _publish(None)
    # GC every _SNAPSHOT_GC_EVERY publishes rather than every write: it parses the retained
    # generation manifests + scans the blob store (O(generations x repo)), which is wasteful
    # to repeat on each single-file write. keep_last bounds accumulation between sweeps.
    # Same hang class as the full walk: first-publish GC of a mislocated store
    # must not run on the write hot path.
    if allow_full_walk and _snapshot_should_gc(Path(project_root).resolve()):
        search_snapshots.collect_garbage(project_root, keep_last=10, watchdog=watchdog)
    return snapshot_id


def get_file_hash(file_path: str) -> str:
    fp = Path(file_path)
    h = hashlib.md5()
    with fp.open("rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


# P10 (2026-10-02): one drift question, one matcher.
#
# cache_delta's "Always hash" ("a restore/copy can preserve both mtime and
# size") and index_delta's stat-first fast path (Anh 2026-08-10) answered the
# SAME question -- "has this file changed since it was last hashed?" -- two
# different ways, and the always-hash half regressed large repos to
# O(read-everything) PER PROBE: measured 14.6s in-process on 49. CUA (~3900
# indexed files), re-paid on EVERY 0-hit search_code A03 probe, 168-245s via
# a loaded daemon. The unified answer: hash a file only when its stat
# signature (st_size, st_mtime_ns, st_ino) differs from the signature recorded
# when it was last hashed. A copy/replace gets a NEW file index on NTFS, so
# the guarantee the always-hash comment made is kept; the one undetectable
# edit is an in-place rewrite that ALSO restores mtime_ns and size (same
# inode) -- pinned as the documented boundary in
# tests/test_cache_delta_isolation.py.
#
# Cost contract: a cold process hashes every probed file ONCE (the probe must
# measure, not guess); afterwards an unchanged file is never re-read.
_FILE_HASH_SIG_MEMO: dict = {}
_FILE_HASH_SIG_MEMO_LOCK = threading.Lock()
_FILE_HASH_SIG_MEMO_MAX = 200_000


def file_stat_signature(fp) -> tuple:
    """The cheap change signal: (st_size, st_mtime_ns, st_ino)."""
    st = fp.stat()
    return (st.st_size, st.st_mtime_ns, st.st_ino)


def get_file_hash_stat_gated(file_path) -> str:
    """get_file_hash, but O(stat) for a file whose signature is unchanged.

    One matcher for every drift question (cache_delta, index_delta, the
    search_code A03 probe). A file whose (st_size, st_mtime_ns, st_ino) equals
    the signature recorded at its last hash is never re-read; anything else --
    content edit, mtime bump, copy/replace (new inode on NTFS) -- is re-hashed
    once and re-memoized. Thread-safe; a check-then-set race costs at most one
    duplicate hash, never a stale answer (the loser's entry has the loser's
    signature and simply never matches again).
    """
    fp = Path(file_path)
    key = os.path.normcase(str(fp))
    sig = file_stat_signature(fp)
    with _FILE_HASH_SIG_MEMO_LOCK:
        hit = _FILE_HASH_SIG_MEMO.get(key)
    if hit is not None and hit[0] == sig:
        return hit[1]
    digest = get_file_hash(str(fp))
    with _FILE_HASH_SIG_MEMO_LOCK:
        if len(_FILE_HASH_SIG_MEMO) >= _FILE_HASH_SIG_MEMO_MAX:
            _FILE_HASH_SIG_MEMO.clear()
        _FILE_HASH_SIG_MEMO[key] = (sig, digest)
    return digest


def clear_file_hash_sig_memo() -> None:
    """Test seam: drop every memoized (signature -> hash) entry."""
    with _FILE_HASH_SIG_MEMO_LOCK:
        _FILE_HASH_SIG_MEMO.clear()

def _is_comment_line(line: str, extension: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if extension == ".py":
        return stripped.startswith("#")
    if extension in {".js", ".jsx", ".ts"}:
        return stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("* ")
    return False


def count_loc(lines: list[str], extension: str) -> int:
    loc = 0
    in_block = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if extension in {".js", ".jsx", ".ts"}:
            if stripped.startswith("/*"):
                in_block = True
            if in_block:
                if stripped.endswith("*/"):
                    in_block = False
                continue
        if _is_comment_line(line, extension):
            continue
        loc += 1
    return loc


# TOOLA F-C10 LOOP FIX stage 1: root-string -> resolved-root memo for _rel_path.
# Bounded like skip_rules._IGNORE_CACHE; a re-targeted junction mid-process is
# the same accepted cost P14 D1 documents there.
_REL_PATH_ROOT_CACHE: dict = {}
_REL_PATH_ROOT_CACHE_MAX = 64


def clear_rel_path_root_cache() -> None:
    """Test seam: drop every memoized root resolution."""
    _REL_PATH_ROOT_CACHE.clear()


def _rel_path(file_path: str | Path, project_root: str | Path) -> str:
    # TOOLA F-C10 LOOP FIX stage 1 round 2 (2026-11-30, audit F1): the returned
    # key must be the CANONICAL one HEAD's resolve+relative_to produced for
    # EVERY spelling HEAD canonicalized -- a lexical slice alone returned
    # "SRC/A.PY" for a case-variant input and kept "..", so a canonical
    # omission/changed_paths key stopped matching (production failure).
    # Design: inside a pinned publish the fast gate resolves each prior record
    # ONCE for its containment guard (search_snapshots) and passes that already
    # resolved path down as _resolved_hint; the membership check here reuses
    # it (zero extra syscalls) and memoizes normcase(spelling) -> canonical
    # spelling per publish, so analyze_file/update_file_cache callers holding
    # the original spelling canonicalize for free. Outside a pin (or on a memo
    # miss, or a spelling carrying "..", or a non-matching prefix such as a
    # relative path / 8.3 alias / junction) the OLD resolve+relative_to form
    # runs unchanged -- canonical by construction, never a lexical guess.
    root_key = str(project_root)
    resolved_root = _REL_PATH_ROOT_CACHE.get(root_key)
    if resolved_root is None:
        resolved_root = Path(project_root).resolve()
        if len(_REL_PATH_ROOT_CACHE) >= _REL_PATH_ROOT_CACHE_MAX:
            _REL_PATH_ROOT_CACHE.clear()
        _REL_PATH_ROOT_CACHE[root_key] = resolved_root
    file_str = str(file_path)
    norm = os.path.normcase(file_str)
    root_norm = os.path.normcase(str(resolved_root))
    canon = getattr(_publish_ignore_pin, "canon", None)
    if canon is not None:
        # CR9 (round 6, leader-directed design): the canon memo keys on the
        # PAIR (resolved-root identity, file spelling). A rootless key let a
        # hit learned under root A answer an ask under an ANCESTOR or
        # UNRELATED root B with A's stale relative key (production: full
        # publish B with pin A active kept the omitted A/src/a.py). Same
        # resolved root under a different case spelling still hits (same
        # root_norm); a foreign root never hits; a root not containing the
        # file has no entry and falls through to the ValueError fallback.
        hit = canon.get((root_norm, norm))
        if hit is not None:
            return hit
    prefix = str(resolved_root)
    if not prefix.endswith(("\\", "/")):
        prefix += os.sep
    # The lexical slice is taken ONLY when the spelling is PROVABLY canonical:
    # normcase-prefix match, no ".." segment (resolve() would collapse it), and
    # EVERY component's case -- directories AND the final filename (CR5) --
    # matches the on-disk spelling learned from an earlier resolve THIS publish.
    # An unlearned or case-variant component, a ".." path, a relative input, an
    # 8.3 alias or a junction prefix all bail to resolve -- never a lexical
    # guess. The final component is NOT assumed case-exact: changed_paths /
    # analyze_file / update_file_cache feed original spellings outside the
    # manifest, so the leaf must be proven like any directory.
    # CR6 (round 4): the memo key is a TUPLE of normcase parent components, so
    # verifying a known chain costs one dict hit per component and NO prefix
    # string rebuilding; the learner inserts only missing components.
    # CR8 (round 5): the tuple is SEEDED with normcase(resolved_root), so a
    # proof learned under root A can never verify a chain under root B (the
    # auditor's two-root junction case: pin A active, _rel_path(B/src/a.py, B)
    # must resolve B's junction, not reuse A's src proof).
    dirs = getattr(_publish_ignore_pin, "dirs", None)
    if dirs is not None and norm.startswith(os.path.normcase(prefix)):
        remainder = file_str[len(prefix):]
        parts = remainder.replace("\\", "/").split("/") if remainder else []
        if parts and ".." not in parts:
            canonical_parts = []
            ok = True
            walk: tuple = (root_norm,)
            for part in parts:
                lowered = part.lower()
                learned = dirs.get((walk, lowered))
                if learned is None or learned != part:
                    ok = False
                    break
                canonical_parts.append(learned)
                walk = walk + (os.path.normcase(lowered),)
            if ok:
                key = "/".join(canonical_parts)
                canon[(root_norm, norm)] = key
                return key
    # Audit F2: the containment guard already resolved THIS record's original
    # spelling and pinned it (set_publish_resolved_hint). Reuse that resolve
    # for the canonical key instead of paying a second _getfinalpathname --
    # the gate still asked include_file with the ORIGINAL path, so the ignore
    # decision sees the same parent components HEAD saw. The hint is trusted
    # only for the exact spelling the guard resolved this iteration.
    hinted = _pinned_resolved_for(file_str)
    resolved_file = hinted if hinted is not None else Path(file_str).resolve()
    resolved_str = str(resolved_file)
    # CR6: split the resolved spelling ONCE. When it carries the resolved-root
    # prefix (the guard's is_relative_to proved containment for the hinted
    # path), the relative parts are a pure string slice -- no pathlib
    # relative_to, which re-parses both paths and re-checks containment per
    # record. A non-prefix resolved spelling keeps relative_to so an
    # out-of-root resolve still raises ValueError exactly like HEAD.
    if resolved_str.startswith(prefix):
        rel_parts = tuple(resolved_str[len(prefix):].replace("\\", "/").split("/"))
    else:
        rel_parts = resolved_file.relative_to(resolved_root).parts
    # CR7 (round 5): the ROOT ITSELF keys as "." exactly like HEAD's
    # str(Path.relative_to(...)) -- an empty relative-parts tuple must never
    # join to "" (analyze_file(root, root)["file"] regressed "." -> "").
    key = "/".join(rel_parts) if rel_parts else "."
    if canon is not None:
        canon[(root_norm, norm)] = key
        canon[(root_norm, os.path.normcase(resolved_str))] = key
        # CR6: learn ONLY missing components. Known components cost one dict
        # hit each; from the first UNKNOWN component the rest of the chain is
        # inserted. Steady state: one hit per known directory + one insert
        # for the new leaf. CR8: the chain tuple is root-seeded.
        if dirs is not None:
            walk: tuple = (root_norm,)
            known = True
            for part in rel_parts:
                lowered = str(part).lower()
                if known:
                    if (walk, lowered) in dirs:
                        walk = walk + (os.path.normcase(lowered),)
                        continue
                    known = False
                if len(dirs) >= _REL_PATH_DIR_CACHE_MAX:
                    dirs.clear()
                dirs[(walk, lowered)] = str(part)
                walk = walk + (os.path.normcase(lowered),)
    return key


# B025: `_skip_reason` is the hot path of BOTH the indexer and `search_code`, and
# this pair of helpers was 81% of a 0-hit search. `_matches_any` was
# `any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns)`: per FILE it
# re-lowercased all 56 patterns (11 secret + 45 junk) and re-dispatched fnmatch
# 56 times. cProfile on one `search_code` call over [A]'s own repo: 4369 files ->
# 8716 `_matches_any` calls -> 246761 genexpr iterations, 0.776s of a 2.032s
# answer. The pattern sets are module constants; nothing in them varies per file.
#
# Fix: compile each glob set ONCE into a single alternation. `fnmatch.translate`
# is the same translator `fnmatch` itself uses, so the accepted language is
# unchanged by construction rather than by re-implementation -- that equivalence
# is swept over 4400 real files by
# tests/test_skip_reason_glob_cost_b025.py::test_the_glob_sets_still_decide_the_same_names.
#
# `_matches_any` is KEPT and still exported: it is the readable form, it is what
# a future glob set would use, and deleting a working helper to inline two calls
# is not an optimisation. It is simply no longer on the hot path.
def _compile_glob_union(patterns: set[str]) -> "re.Pattern[str]":
    # Sorted for a deterministic pattern string (a set's order is not stable
    # across runs), which keeps the compiled regex identical between processes.
    return re.compile("|".join(
        fnmatch.translate(pattern.lower()) for pattern in sorted(patterns)))


def _matches_any(name: str, patterns: set[str]) -> bool:
    low = name.lower()
    return any(fnmatch.fnmatch(low, pattern.lower()) for pattern in patterns)


_SECRET_FILE_RE = _compile_glob_union(SECRET_FILE_GLOBS)
_SKIP_FILE_RE = _compile_glob_union(SKIP_FILE_GLOBS)


def _is_secret_file(file_path: Path) -> bool:
    return _SECRET_FILE_RE.match(file_path.name.lower()) is not None


def _is_generated_or_junk(file_path: Path) -> bool:
    # Order preserved deliberately: the dot test stays FIRST, so a `.gitignore`
    # is "generated_archive_backup_or_internal_ai" and not
    # "unsupported_extension". A candidate fix that hoisted the cheap extension
    # set-lookup ahead of these relabelled 227 files in [A]'s own repo -- both
    # verdicts mean "skip", so nothing failed loudly and only the reason string a
    # caller reads started lying. Pinned by
    # test_a_dotfile_is_generated_not_unsupported.
    low = file_path.name.lower()
    return low.startswith(".") or _SKIP_FILE_RE.match(low) is not None


# R82: .json/.jsonl earn their place in SUPPORTED_EXTENSIONS as CONFIG (package.json,
# tsconfig.json, a schema next to the code that reads it). But the same extension is
# also the default serialisation for produced records — job results, queue entries,
# ledger rows — and a live repo accumulates those by the ten-thousand. Indexing them
# buys nothing (they carry no symbols, no imports, nothing a CA searches for) and costs
# the whole build: see the SKIP_DIRS note above. So a .json file is indexed when it is
# a KNOWN config name, or a config-shaped name, or sits shallow in the tree; a deep
# unknown .json is data. Config lives near the root by convention; nobody puts
# tsconfig.json eight levels down inside a runs/ directory.
DATA_JSON_MAX_DEPTH = 2
RUNTIME_DATA_DIR_NAMES = {"ledger", "metrics", "dto", "benchmark_reports"}
RUNTIME_DATA_EXTENSIONS = {".json", ".jsonl", ".lock"}
CONFIG_JSON_NAMES = {
    "package.json", "package-lock.json", "tsconfig.json", "jsconfig.json",
    "composer.json", "manifest.json", "settings.json", "launch.json",
    "tasks.json", "pyrightconfig.json", "renovate.json", "vercel.json",
    ".eslintrc.json", ".prettierrc.json", "babel.config.json", "nest-cli.json",
    "angular.json", "firebase.json", "app.json", "now.json", "jest.config.json",
    "agents_registry.json", "council_config.json",
}
CONFIG_JSON_HINTS = ("config", "schema", "settings", "manifest", "registry", "rc")


def _is_data_json(file_path: Path, depth: int | None = None) -> bool:
    """True when a .json/.jsonl file is a produced RECORD rather than config.

    depth = how many directories deep the file sits below the project root. It is
    unknown when the caller only has an absolute path with no root to compare against
    (e.g. the standalone validators), and in that case only the name is judged — the
    conservative direction, since an unknown-depth config keeps being indexed. JSON
    under a known runtime-data directory is always produced state; source files and
    human-readable reports beside it remain eligible through normal extension rules."""
    name = file_path.name.lower()
    if file_path.suffix.lower() == ".jsonl":
        return True  # line-delimited records; never a config format
    if (file_path.suffix.lower() in RUNTIME_DATA_EXTENSIONS
            and any(part.lower() in RUNTIME_DATA_DIR_NAMES for part in file_path.parent.parts)):
        return True
    if name in CONFIG_JSON_NAMES:
        return False
    if any(hint in name for hint in CONFIG_JSON_HINTS):
        return False
    if depth is None:
        return False
    return depth > DATA_JSON_MAX_DEPTH


def _depth_below_root(file_path: Path, project_root: str | Path | None) -> int | None:
    if not project_root:
        return None
    try:
        # P14 D1: try the cheap lexical relative_to FIRST. Hot callers already
        # pass a resolved root joined onto the file path, so this hits without
        # touching the filesystem; the old code resolved BOTH paths per call
        # (30064 _getfinalpathname syscalls, 0.83 s, per one CUA text scan).
        return len(Path(file_path).relative_to(Path(project_root)).parts) - 1
    except ValueError:
        pass
    try:
        return len(Path(file_path).resolve().relative_to(Path(project_root).resolve()).parts) - 1
    except Exception:
        return None


# TOOLA F-C10 LOOP FIX stage 1 (2026-11-30): publish-scoped ignore-overlay pin.
# The fast-path prior-record gate used to re-stat .orchestrator_ignore +
# .gitignore for EVERY record (~0.5-0.6 s/pass on 50. MUSE, where neither file
# exists). search_snapshots.publish_snapshot loads the overlay ONCE per publish
# and pins it here for the gate loop; _should_scan_file then asks _skip_reason
# with the pinned pair. Thread-local so concurrent publishers never share a
# pin; the publisher clears it in a finally, and the capture loops never read
# it (they keep the fresh per-file gate).
# Round 2 (audit F1/F2): the same pin carries (a) a per-publish canonical-
# spelling memo (_publish_ignore_pin.canon) that _rel_path consults, and (b)
# the guard's already-resolved path for the record being gated
# (_publish_ignore_pin.resolved_hint), so the include_file membership check
# reuses the ONE resolve the containment guard already paid instead of
# resolving the file again. Both live ONLY for the prior-record gate loop.
_publish_ignore_pin = threading.local()


def pin_publish_ignore_overlay(project_root, overlay) -> None:
    """Publisher seam: pin (skips, unskips) for this thread's gate loop.

    Round 2 (audit F1/F2): also opens the publish-scoped canonical-spelling
    memo (_publish_ignore_pin.canon) and the directory-case memo
    (_publish_ignore_pin.dirs) that _rel_path consults to canonicalize keys
    WITHOUT a per-file resolve. Cleared together with the overlay pin.
    """
    pins = getattr(_publish_ignore_pin, "pins", None)
    if pins is None:
        pins = {}
        _publish_ignore_pin.pins = pins
    pins[str(project_root)] = overlay
    _publish_ignore_pin.canon = {}
    _publish_ignore_pin.dirs = {}
    _publish_ignore_pin.resolved_hint = None


def clear_publish_ignore_overlay() -> None:
    """Publisher seam: drop every pin for this thread (finally block)."""
    _publish_ignore_pin.pins = {}
    _publish_ignore_pin.canon = None
    _publish_ignore_pin.dirs = None
    _publish_ignore_pin.resolved_hint = None
    _publish_ignore_pin.proven_parents = None
    _publish_ignore_pin.lfc10_seeded = None
    _publish_ignore_pin.lfc10_parent_proof = None


def set_publish_resolved_hint(original, resolved) -> None:
    """Publisher seam (round 2, audit F2): hand the guard's resolved path for
    THIS record to the membership check. The gate still asks include_file with
    the ORIGINAL spelling (HEAD argument semantics); only _rel_path's canonical
    key computation reuses the resolve. Cleared by the publisher per record.
    """
    _publish_ignore_pin.resolved_hint = (str(original), resolved)


def clear_publish_resolved_hint() -> None:
    _publish_ignore_pin.resolved_hint = None


def prove_publish_parent_dirs(project_root, rel_paths) -> None:
    """Publisher seam (stage 2 round 2, 2026-12-01): NO-OP kept for call-shape
    compatibility with the round 1 publisher and the auditor's TOCTOU hook.

    Round 1 proved parent dirs ONCE at publish start and the reuse branch
    trusted that proof. The blind audit (S2B-01/02) showed the proof is stale
    by gate time: a parent swapped for an escaping junction AFTER the proof
    (or between prove and gate) let an out-of-root leaf ride the reuse when
    its (mtime_ns, size) matched. Round 2 moves the ENTIRE safety decision
    into the gate itself (verify_reuse_record: fresh per-component
    FindFirstFileExW at gate time), so no publish-start proof is consulted.
    """
    return None


# TOOLA F-C10 LOOP FIX stage 2 round 2 (2026-12-01, audit S2B-01/02/03):
# gate-time reuse verification. ONE fresh FindFirstFileExW per path component
# (O(depth) find-first calls per record; NO resolve, NO cached proof):
#   * every parent must be a real directory (FILE_ATTRIBUTE_DIRECTORY, no
#     FILE_ATTRIBUTE_REPARSE_POINT) whose ON-DISK name matches the manifest
#     component EXACTLY (case-sensitive) -- a junction/symlink parent swap at
#     ANY time before this record's gate is refused here, at gate time;
#   * the leaf must be non-reparse with an exact-case on-disk name match (a
#     case-only rename makes the manifest spelling stale -> full gate), and
#     its FRESH (size, mtime_ns) must equal the prior record's stored stat.
# FindFirstFileExW does not follow the FINAL component's reparse point, and
# every intermediate component was just proven non-reparse, so the leaf data
# describes the in-root file itself -- never a junction target. Measured on
# work50lf: FFX (size, mtime) equals os.lstat for 5913/5913 records; ~123 us
# per record (depth mean 3.48) vs ~46 us for the round-1 leaf-only lstat.
# Non-Windows or any setup failure -> helper unavailable -> every record
# takes the full stage 1 gate (fail closed, never fail open).
class _LFC10_FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32),
                ("dwHighDateTime", ctypes.c_uint32)]


class _LFC10_FIND_DATA(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", ctypes.c_uint32),
        ("ftCreationTime", _LFC10_FILETIME),
        ("ftLastAccessTime", _LFC10_FILETIME),
        ("ftLastWriteTime", _LFC10_FILETIME),
        ("nFileSizeHigh", ctypes.c_uint32),
        ("nFileSizeLow", ctypes.c_uint32),
        ("dwReserved0", ctypes.c_uint32),
        ("dwReserved1", ctypes.c_uint32),
        ("cFileName", ctypes.c_wchar * 260),
        ("cAlternateFileName", ctypes.c_wchar * 14),
    ]


_LFC10_FILETIME_EPOCH_DIFF = 116444736000000000  # 1601->1970, 100ns units
_LFC10_ATTR_REPARSE = 0x400
_LFC10_ATTR_DIRECTORY = 0x10
_LFC10_INVALID_HANDLE = ctypes.c_void_p(-1).value


def _lfc10_make_find_first():
    if os.name != "nt":
        return None, None, None
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ffx = k32.FindFirstFileExW
        ffx.argtypes = [ctypes.c_wchar_p, ctypes.c_int,
                        ctypes.POINTER(_LFC10_FIND_DATA), ctypes.c_int,
                        ctypes.c_void_p, ctypes.c_uint32]
        ffx.restype = ctypes.c_void_p
        fc = k32.FindClose
        fc.argtypes = [ctypes.c_void_p]
        fc.restype = ctypes.c_int
        gfa = k32.GetFileAttributesW
        gfa.argtypes = [ctypes.c_wchar_p]
        gfa.restype = ctypes.c_uint32
        return ffx, fc, gfa
    except (OSError, AttributeError):
        return None, None, None


_LFC10_FFX, _LFC10_FC, _LFC10_GFA = _lfc10_make_find_first()
# Round 5 (audit S2R4B-01): the WIN32_FIND_DATA output buffer is PER-CALL (a local
# _LFC10_FIND_DATA() inside verify_reuse_record / reprove_reuse_parent_cases), NEVER
# this module global. A shared global let a concurrent publish on another thread
# overwrite the leaf attributes between FindClose and the attribute read (symlink
# 1056 -> regular 32), keeping an escaped record. _LFC10_DATA / _LFC10_DATA_REF are
# retained ONLY as a zeroed introspection anchor for test harnesses; no production
# FindFirstFileExW call writes into them.
_LFC10_DATA = _LFC10_FIND_DATA()
_LFC10_DATA_REF = ctypes.byref(_LFC10_DATA)
_LFC10_INVALID_ATTR = 0xFFFFFFFF


def verify_reuse_record(root_str: str, rel: str, prior_mtime_ns, prior_size) -> bool:
    """True ONLY when the record is provably unchanged AND safe AT THIS MOMENT.

    Two layers of FRESH evidence per record (audit S2R2C-01):
      * a per-pass parent CASE+DIRECTORY proof via FindFirstFileExW, memoized
        per DISTINCT parent path and RESET at the start of every gate pass
        (reset_reuse_parent_proof). FFX returns the actual on-disk name, so a
        case-only parent rename between publishes fails the fresh pass's proof.
      * a PER-RECORD, NON-MEMOIZED reparse+directory recheck of EVERY parent via
        GetFileAttributesW, taken at this record's decision time. This is what
        closes the same-pass sibling window: a parent swapped for an escaping
        junction by an earlier record's callback is reparse NOW, so this record
        fails even though the pass's case proof memo still says True. GFA does
        not follow the final component's reparse point.
      * the LEAF via FindFirstFileExW: exact-case on-disk name, non-reparse,
        non-directory, FRESH (size, mtime_ns) equal to the prior record.
    Any mismatch, missing stat field, unavailable helper, or OS error answers
    False -> the caller runs the full stage 1 gate (fail closed, never raises
    from the helper). The capture loops never call this.
    """
    if _LFC10_FFX is None or _LFC10_GFA is None:
        return False
    if not isinstance(prior_mtime_ns, int) or not isinstance(prior_size, int):
        return False
    parts = rel.split("/")
    if not parts or any(p in ("", ".", "..") for p in parts):
        return False
    ffx = _LFC10_FFX
    fc = _LFC10_FC
    gfa = _LFC10_GFA
    data = _LFC10_FIND_DATA()
    ref = ctypes.byref(data)
    invalid = _LFC10_INVALID_HANDLE
    proof = getattr(_publish_ignore_pin, "lfc10_parent_proof", None)
    if proof is None:
        proof = {}
        _publish_ignore_pin.lfc10_parent_proof = proof
    try:
        cur = root_str
        for comp in parts[:-1]:
            cur = cur + os.sep + comp
            if proof.get(cur) is not True:
                handle = ffx(cur, 1, ref, 0, None, 0)
                if handle == invalid or handle is None:
                    return False
                fc(handle)
                if (data.cFileName != comp
                        or (data.dwFileAttributes
                            & (_LFC10_ATTR_REPARSE | _LFC10_ATTR_DIRECTORY))
                        != _LFC10_ATTR_DIRECTORY):
                    return False
                proof[cur] = True
            # Per-record fresh reparse+directory recheck (no memo): catches a
            # same-pass parent junction/symlink swap at this record's decision.
            attr = gfa(cur)
            if (attr == _LFC10_INVALID_ATTR
                    or (attr & (_LFC10_ATTR_REPARSE | _LFC10_ATTR_DIRECTORY))
                    != _LFC10_ATTR_DIRECTORY):
                return False
        cur = cur + os.sep + parts[-1]
        handle = ffx(cur, 1, ref, 0, None, 0)
        if handle == invalid or handle is None:
            return False
        fc(handle)
        if (data.cFileName != parts[-1]
                or (data.dwFileAttributes
                    & (_LFC10_ATTR_REPARSE | _LFC10_ATTR_DIRECTORY)) != 0):
            return False
        size = (data.nFileSizeHigh << 32) | data.nFileSizeLow
        ft = data.ftLastWriteTime
        raw = (ft.dwHighDateTime << 32) | ft.dwLowDateTime
        mtime_ns = (raw - _LFC10_FILETIME_EPOCH_DIFF) * 100
        return size == prior_size and mtime_ns == prior_mtime_ns
    except OSError:
        return False


def reset_reuse_parent_proof() -> None:
    """Publisher seam (stage 2 round 3): drop the per-pass parent CASE proof memo
    at the START of each fast gate loop, so every publish re-proves parent case
    with fresh FindFirstFileExW calls (a between-publish case-only parent rename
    is caught). The per-record reparse recheck inside verify_reuse_record is NOT
    memoized and runs for every record regardless of this memo."""
    _publish_ignore_pin.lfc10_parent_proof = {}


def reprove_reuse_parent_cases() -> set:
    """Publisher seam (stage 2 round 4, audit S2R3B-01): END-OF-PASS re-proof of
    every DISTINCT parent the gate pass memoized. One fresh FindFirstFileExW per
    memoized parent path; returns the set of parent paths whose on-disk CASE (or
    directory/non-reparse status) no longer matches the spelling the pass proved.
    A same-pass parent case-only rename by an earlier record's include_file
    callback keeps the leaf stat and the GFA reparse attr (16), so the per-record
    GFA recheck cannot see it; this sweep re-proves the case AFTER all callbacks
    have run and the publisher re-gates every reused record under a changed
    parent. O(distinct parents) FFX calls (~662 on work50lf, ~35 ms), NOT
    O(records). Empty set when nothing changed (the steady state)."""
    proof = getattr(_publish_ignore_pin, "lfc10_parent_proof", None)
    if not proof or _LFC10_FFX is None:
        return set()
    ffx = _LFC10_FFX
    fc = _LFC10_FC
    data = _LFC10_FIND_DATA()
    ref = ctypes.byref(data)
    invalid = _LFC10_INVALID_HANDLE
    changed = set()
    for parent in proof:
        comp = parent.rsplit(os.sep, 1)[-1]
        try:
            handle = ffx(parent, 1, ref, 0, None, 0)
            if handle == invalid or handle is None:
                changed.add(parent)
                continue
            fc(handle)
            if (data.cFileName != comp
                    or (data.dwFileAttributes
                        & (_LFC10_ATTR_REPARSE | _LFC10_ATTR_DIRECTORY))
                    != _LFC10_ATTR_DIRECTORY):
                changed.add(parent)
        except OSError:
            changed.add(parent)
    return changed

def seed_publish_canon_for_proven(project_root, records) -> None:
    """Publisher seam (stage 2 round 2): pre-populate the per-publish canonical
    memo from the prior manifest keys -- a MEMBERSHIP-lookup optimization ONLY
    (spares _rel_path a per-record resolve). It is NOT a safety proof: reuse
    SAFETY is decided per record at gate time by verify_reuse_record (fresh
    exact-case non-reparse chain + fresh stat). A record whose disk state
    changed after this seed (parent junction swap, case-only rename) FAILS
    that verification and takes the full stage 1 gate; the publisher then
    calls unseed_publish_canon_for_record for it, so the membership check
    re-derives the canonical key from a REAL resolve (a stale seeded entry
    can never keep or mis-drop a changed record). Entries here have the same
    shape as stage 1 learned entries (plain str); _rel_path is UNCHANGED.
    Dies with the pin; capture loops never depend on it.
    """
    dirs = getattr(_publish_ignore_pin, "dirs", None)
    canon = getattr(_publish_ignore_pin, "canon", None)
    if dirs is None or canon is None:
        return
    resolved_root = _REL_PATH_ROOT_CACHE.get(str(project_root))
    if resolved_root is None:
        resolved_root = Path(project_root).resolve()
        if len(_REL_PATH_ROOT_CACHE) >= _REL_PATH_ROOT_CACHE_MAX:
            _REL_PATH_ROOT_CACHE.clear()
        _REL_PATH_ROOT_CACHE[str(project_root)] = resolved_root
    root_norm = os.path.normcase(str(resolved_root))
    root_str = str(resolved_root)
    prefix = root_str if root_str.endswith(("\\", "/")) else root_str + os.sep
    seeded = getattr(_publish_ignore_pin, "lfc10_seeded", None)
    if seeded is None:
        seeded = {}
        _publish_ignore_pin.lfc10_seeded = seeded
    for rec in records:
        rel = rec.get("path") if isinstance(rec, dict) else None
        if not isinstance(rel, str) or not rel:
            continue
        parts = rel.replace("\\", "/").split("/")
        if not parts or ".." in parts or any(p in ("", ".") for p in parts):
            continue
        _learn_parts(dirs, parts, root_norm)
        spelling = prefix + rel.replace("/", os.sep)
        key = (root_norm, os.path.normcase(spelling))
        canon[key] = rel
        seeded[key] = tuple(parts)


def unseed_publish_canon_for_record(project_root, rel) -> None:
    """Publisher seam (stage 2 round 2, audit S2B-03): drop the SEEDED canon
    entry and its learned component chain for a record that FAILED gate-time
    verification, so the full stage 1 gate's membership check re-derives the
    canonical key from a real resolve (a case-only rename must obey the FRESH
    canonical omission, not the stale manifest spelling). Only entries this
    publish seeded are removed; entries learned from real resolves stay.
    """
    canon = getattr(_publish_ignore_pin, "canon", None)
    dirs = getattr(_publish_ignore_pin, "dirs", None)
    seeded = getattr(_publish_ignore_pin, "lfc10_seeded", None)
    if canon is None or seeded is None:
        return
    resolved_root = _REL_PATH_ROOT_CACHE.get(str(project_root))
    if resolved_root is None:
        return
    root_norm = os.path.normcase(str(resolved_root))
    root_str = str(resolved_root)
    prefix = root_str if root_str.endswith(("\\", "/")) else root_str + os.sep
    parts = rel.replace("\\", "/").split("/")
    spelling = prefix + rel.replace("/", os.sep)
    key = (root_norm, os.path.normcase(spelling))
    if seeded.pop(key, None) is None:
        return
    canon.pop(key, None)
    if dirs is not None:
        walk: tuple = (root_norm,)
        for part in parts:
            lowered = str(part).lower()
            dirs.pop((walk, lowered), None)
            walk = walk + (os.path.normcase(lowered),)


def _pinned_resolved_for(file_str: str):
    """Return the guard-resolved Path for this exact spelling, or None."""
    hint = getattr(_publish_ignore_pin, "resolved_hint", None)
    if hint is not None and hint[0] == file_str:
        return hint[1]
    return None


# Round 2 (audit F1) / round 3 (audit CR5): per-publish NAME-CASE memo backing
# the conservative lexical slice in _rel_path. Keyed (normcase(parent),
# name-lower) -> the on-disk spelling of that component -- DIRECTORIES and the
# FINAL FILENAME alike, learned ONLY from a resolve() (the guard's hint resolve
# or the fallback resolve), never a case-insensitive filesystem-exists guess,
# which would confirm ANY case variant as canonical. An unlearned or
# case-mismatched component makes the slice bail to resolve, so a case-variant
# spelling can never produce a non-canonical key (CR5: the round-2 slice kept
# parts[-1] verbatim, so src/B.PY survived after src/a.py taught the directory;
# the final component is NOT case-exact by construction for changed_paths /
# analyze_file / update_file_cache spellings outside the manifest). Bounded per
# publish; dies with the pin (a rename mid-publish costs one stale entry until
# the next publish, same accepted shape as the overlay pin).
_REL_PATH_DIR_CACHE_MAX = 8192


def _dir_case_learn(root_key: str, resolved_file: Path, resolved_root: Path) -> None:
    """Learn the on-disk case of EVERY component (dirs + final filename)
    from a resolve result. CR5: the leaf is learned too, so the slice can
    only fire for a leaf whose exact case a real resolve already proved.

    CR6 (round 4): the hot path no longer calls this wrapper -- _rel_path
    learns inline from its ALREADY-SPLIT parts (one relative_to total, no
    full-chain re-walk). This Path-based entry stays for any other caller.
    CR8 (round 5): the memo is ROOT-SEEDED -- proofs learned under one
    resolved root never verify a chain under another root.
    """
    dirs = getattr(_publish_ignore_pin, "dirs", None)
    if dirs is None:
        return
    try:
        rel_parts = resolved_file.relative_to(resolved_root).parts
    except ValueError:
        return
    _learn_parts(dirs, rel_parts, os.path.normcase(str(resolved_root)))


def _learn_parts(dirs: dict, rel_parts, root_norm: str) -> None:
    """CR6: learn ONLY components missing from the memo. The memo key is
    (normcase-parent-tuple, name-lower); the parent tuple is carried along,
    so a fully-known directory chain costs one dict hit per component and
    zero prefix-string rebuilding; on the 5913-record steady state only the
    new leaf is inserted. No relative_to here -- the caller hands over
    already-split parts.
    CR8 (round 5): the parent tuple is SEEDED with normcase(resolved_root),
    so a proof learned under root A can never verify a chain under root B
    (the auditor's two-root junction case). One extra tuple element, same
    one-dict-hit-per-component steady state."""
    prefix_parts: tuple = (root_norm,)
    for part in rel_parts:
        lowered = str(part).lower()
        k = (prefix_parts, lowered)
        if k not in dirs:
            if len(dirs) >= _REL_PATH_DIR_CACHE_MAX:
                dirs.clear()
            dirs[k] = str(part)
        prefix_parts = prefix_parts + (os.path.normcase(lowered),)


def _ignored_name_with_overlay(parts, extra_skips, unskips) -> "str | None":
    # The FILE-gate precedence of skip_rules.ignored_directory_name, applied to
    # an ALREADY-LOADED overlay pair instead of re-loading it per call. Kept
    # byte-for-byte equivalent to that function's loop (B027c): .council can
    # never be hidden, `!name` wins over any skip, then the project-declared
    # skip, then the global set. Pinned by the overlay agreement sweep.
    for part in parts:
        name = str(part).lower()
        if name in DOT_DIRS_SEARCHABLE:
            continue
        if name_matches_ignore(name, unskips):
            continue
        if name_matches_ignore(name, extra_skips):
            return name
        if name in SKIP_DIRS or name_matches_ignore(name, SKIP_DIR_GLOBS):
            return name
    return None


def _skip_reason(file_path: Path, project_root: str | Path | None = None,
                 _pinned_overlay: "tuple[frozenset[str], frozenset[str]] | None" = None) -> str | None:
    if _is_secret_file(file_path):
        return "secret_like_filename"
    if _is_generated_or_junk(file_path):
        return "generated_archive_backup_or_internal_ai"
    if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        return "unsupported_extension"
    if (file_path.suffix.lower() == ".lock"
            and any(part.lower() in RUNTIME_DATA_DIR_NAMES for part in file_path.parent.parts)):
        return "runtime_state_not_source"
    # TOOLA-50MUSE (2026-11-29): room-watcher IPC state is runtime, not source.
    # The _vm_room_v3.*.json family (ack.<seat> / presence.<seat>, any project)
    # churns every ~2s; indexed, it re-opened the INDEX/manifest set mismatch on
    # every write (retry_failed -> O(repo) _reindex_from_disk on the hot path).
    # ONE rule here reaches every gate: build_index, _reconcile_external_files,
    # _reindex_from_disk, the publish include_file lambdas and targeted repair all
    # ask _should_scan_file -> _skip_reason.
    if (file_path.name.startswith("_vm_room_v3.")
            and file_path.suffix.lower() == ".json"):
        return "runtime_ipc_not_source"
    if file_path.suffix.lower() in (".json", ".jsonl") and _is_data_json(
        file_path, _depth_below_root(file_path, project_root)
    ):
        return "data_json_not_source"
    # B027c: ask the shared gate, not the raw set. `project_root` reached this
    # function before B027c and was never used for the directory decision, so a
    # `!name` un-skip opened the walk and this line closed it again.
    # TOOLA F-C10 LOOP FIX stage 1: a pinned overlay (publish-scoped, loaded
    # ONCE by the publisher) skips the per-record .orchestrator_ignore +
    # .gitignore stats inside ignored_directory_name -> load_project_ignore.
    # The precedence below is the SAME one ignored_directory_name applies;
    # without a pin the shared gate is asked exactly as before.
    if _pinned_overlay is not None and project_root is not None:
        extra_skips, unskips = _pinned_overlay
        ignored = _ignored_name_with_overlay(file_path.parts, extra_skips, unskips)
    else:
        ignored = ignored_directory_name(file_path.parts, project_root)
    if ignored is not None:
        return f"ignored_directory:{ignored}"
    return None


def _infer_purpose(rel_path: str, group: str, symbols: list[dict]) -> str:
    name = Path(rel_path).name.lower()
    if name == "orchestrator_server.py":
        return "HTTP/MCP server that exposes project tools."
    if name == "code_tools.py":
        return "Tool implementations shared by REST and MCP entrypoints."
    if name == "surgical_mapper.py":
        return "Project-map and per-file cache generator."
    if name == "orchestrator_ui.py":
        return "Desktop UI wrapper for running and monitoring the orchestrator."
    if name == "agent_workflow.md":
        return "Workflow contract for CA/worker collaboration."
    if name == "readme.md":
        return "Human setup and usage documentation."
    if group == "entrypoint":
        return "Application entrypoint."
    if group == "config":
        return "Configuration or dependency metadata."
    if group == "doc":
        return "Project documentation."
    if symbols:
        names = ", ".join(s.get("name", "") for s in symbols[:3] if s.get("name"))
        return f"Source module defining {names}." if names else "Source module."
    return group or "unknown"


def classify_group(file_path: str, project_root: str) -> str:
    rel = Path(file_path).resolve().relative_to(Path(project_root).resolve())
    rel_str = str(rel).replace("\\", "/")
    rel_low = rel_str.lower()
    suffix = Path(file_path).suffix.lower()
    name = Path(file_path).name.lower()

    # B027c: same shared gate as _skip_reason, for the same reason.
    if ignored_directory_name(rel.parts, project_root) is not None:
        return "ignored"
    if _is_secret_file(Path(file_path)):
        return "secret"
    if _is_generated_or_junk(Path(file_path)):
        return "generated"
    if rel_low.startswith("tests/") or "/tests/" in rel_low:
        return "test"
    if rel_low.startswith("ui/") or "/ui/" in rel_low:
        return "ui"
    if name in ENTRYPOINT_FILES or name == "orchestrator_server.py":
        return "entrypoint"
    if name in {"requirements.txt", "package-lock.json"}:
        return "config"
    if name == "package.json":
        try:
            content = Path(file_path).read_text(encoding="utf-8", errors="ignore")
            data = json.loads(content)
            if isinstance(data, dict) and data.get("bin"):
                return "entrypoint"
        except Exception:
            pass
        return "config"
    if suffix in {".cfg", ".ini", ".toml", ".xml", ".json", ".lock"}:
        return "config"
    if suffix == ".md":
        return "doc"
    if suffix in {".py", ".js", ".jsx", ".ts"}:
        return "source"
    if suffix in {".bat", ".ps1", ".reg"}:
        return "script"
    if suffix == ".html":
        return "ui"
    return "unknown"


def _language_for_extension(extension: str) -> str | None:
    return {
        ".py": "python",
        ".js": "javascript",
        ".jsx": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".html": "html",
        ".css": "css",
        ".json": "json",
        ".yaml": "yaml",
        ".yml": "yaml",
        ".toml": "toml",
        ".md": "markdown",
        ".ps1": "powershell",
        ".bat": "batch",
        ".sh": "shell",
        ".sql": "sql",
        ".xml": "xml",
        ".txt": "text",
    }.get(extension)


def _human_language_hints(source: str) -> list[str]:
    hints: list[str] = []
    vietnamese_marks = "ăâđêôơưáàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ"
    low = source.lower()
    if any(ch in low for ch in vietnamese_marks):
        hints.append("vi")
    if re.search(r"\b(the|and|with|for|from|return|project|workflow|cache)\b", low):
        hints.append("en")
    return hints[:3]


def _read_hint(group: str, loc: int, symbols: list[dict]) -> str:
    if loc > 500:
        return "large_file: use symbols, search, or bounded ranges before full read"
    if symbols:
        return "symbol_routed: use function/class refs from INDEX first"
    if group in {"doc", "config"} and loc <= 120:
        return "small_context: full read acceptable if needed"
    return "metadata_first: search or read narrow ranges"


def _file_weight(group: str, loc: int, complexity: int, rel: str) -> int:
    weight = 1
    if group == "entrypoint":
        weight += 8
    elif group in {"source", "ui"}:
        weight += 4
    elif group == "test":
        weight += 2
    if Path(rel).name.lower() in IMPORTANT_FILENAMES:
        weight += 5
    weight += min(5, max(0, loc // 150))
    weight += min(5, max(0, complexity // 20))
    return weight


def _extract_python_symbols(source: str) -> tuple[list[dict], list[str], int]:
    symbols: list[dict] = []
    imports: list[str] = []
    complexity = 0
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _extract_symbols_with_regex(source, ".py")

    # Only scan top-level definitions + one-level class methods.
    # ast.walk recurses into nested helpers, causing false "symbols removed" in validate_symbols.
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append({
                "type": "function",
                "name": node.name,
                "line_start": node.lineno,
                "line_end": getattr(node, "end_lineno", node.lineno),
            })
        elif isinstance(node, ast.ClassDef):
            symbols.append({
                "type": "class",
                "name": node.name,
                "line_start": node.lineno,
                "line_end": getattr(node, "end_lineno", node.lineno),
            })
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.append({
                        "type": "method",
                        "name": f"{node.name}.{sub.name}",
                        "line_start": sub.lineno,
                        "line_end": getattr(sub, "end_lineno", sub.lineno),
                    })
        elif isinstance(node, ast.Assign):
            if getattr(node, "col_offset", 0) == 0:
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id.upper() == target.id:
                        symbols.append({
                            "type": "global_constant",
                            "name": target.id,
                            "line_start": node.lineno,
                            "line_end": getattr(node, "end_lineno", node.lineno),
                        })
        elif isinstance(node, ast.Import):
            imports.extend(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module.split(".", 1)[0])

    # Complexity: count branching nodes at any depth
    for node in ast.walk(tree):
        if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.BoolOp, ast.ExceptHandler)):
            complexity += 1

    symbols.sort(key=lambda item: (item["line_start"], item["name"]))
    return symbols, imports, complexity


def _extract_symbols_with_parser(source: str, extension: str) -> tuple[list[dict], list[str], int]:
    symbols: list[dict] = []
    imports: list[str] = []
    complexity = 0

    if not TREE_SITTER_AVAILABLE:
        return symbols, imports, complexity

    language_name = _language_for_extension(extension)
    if not language_name:
        return symbols, imports, complexity

    try:
        parser = get_parser(language_name)
        tree = parser.parse(source.encode("utf-8"))
        root = tree.root_node
        for node in root.walk():
            typ = node.type
            if typ in {"function_definition", "function_declaration", "method_definition", "class_definition", "class"}:
                name = None
                for child in node.children:
                    if child.type == "identifier":
                        name = source[child.start_byte:child.end_byte].strip()
                        break
                if name:
                    symbols.append({
                        "type": "function" if "function" in typ else "class",
                        "name": name,
                        "line_start": node.start_point[0] + 1,
                        "line_end": node.end_point[0] + 1,
                    })
            if typ == "import_statement" or typ == "import_clause" or typ == "import" or typ == "import_declaration":
                imports.extend([source[child.start_byte:child.end_byte].strip() for child in node.children if child.type == "string" or child.type == "identifier"])
        complexity = source.count("if ") + source.count("else") + source.count("for ") + source.count("while ")
    except (ValueError, RuntimeError, TypeError) as exc:
        logging.getLogger(__name__).debug("tree-sitter parse failed: %s", exc)
    return symbols, imports, complexity


def _extract_symbols_with_regex(source: str, extension: str) -> tuple[list[dict], list[str], int]:
    symbols: list[dict] = []
    imports: list[str] = []
    complexity = 0
    lines = split_lines(source)

    def _estimate_block_end(start_index: int) -> int:
        start_line = lines[start_index - 1]
        base_indent = len(start_line) - len(start_line.lstrip())
        if extension == ".py":
            for j in range(start_index, len(lines)):
                line = lines[j]
                stripped_line = line.strip()
                if not stripped_line or stripped_line.startswith("#"):
                    continue
                indent = len(line) - len(line.lstrip())
                if indent <= base_indent:
                    return j
            return len(lines)

        balance = 0
        seen_open = False
        for j in range(start_index - 1, len(lines)):
            balance += lines[j].count("{") - lines[j].count("}")
            seen_open = seen_open or "{" in lines[j]
            if seen_open and balance <= 0:
                return j + 1
        return start_index

    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped:
            continue
        if extension == ".py":
            if stripped.startswith("def "):
                name = stripped.split("def ", 1)[1].split("(", 1)[0].strip()
                symbols.append({"type": "function", "name": name, "line_start": i, "line_end": _estimate_block_end(i)})
            elif stripped.startswith("class "):
                name = stripped.split("class ", 1)[1].split("(", 1)[0].split(":", 1)[0].strip()
                symbols.append({"type": "class", "name": name, "line_start": i, "line_end": _estimate_block_end(i)})
            elif re.match(r"^[A-Z0-9_]+\s*=", stripped):
                name = stripped.split("=", 1)[0].strip()
                symbols.append({"type": "global_constant", "name": name, "line_start": i, "line_end": i})
            elif stripped.startswith("import "):
                imports.extend([part.strip().split(".")[0] for part in stripped[len("import "):].split(",")])
            elif stripped.startswith("from "):
                imports.append(stripped.split()[1].split(".")[0])
        if extension in {".js", ".jsx", ".ts"}:
            if stripped.startswith("function "):
                name = stripped.split("function ", 1)[1].split("(", 1)[0].strip()
                symbols.append({"type": "function", "name": name, "line_start": i, "line_end": _estimate_block_end(i)})
            elif re.match(r"^(const|let|var)\s+[A-Z0-9_]+\s*=", stripped):
                name = stripped.split()[1].split("=")[0].strip()
                symbols.append({"type": "global_constant", "name": name, "line_start": i, "line_end": i})
            elif stripped.startswith("class "):
                name = stripped.split("class ", 1)[1].split("{", 1)[0].strip()
                symbols.append({"type": "class", "name": name, "line_start": i, "line_end": _estimate_block_end(i)})
            elif stripped.startswith("import "):
                imports.append(stripped.split()[1].strip().split(".")[0])
            elif stripped.startswith("const ") or stripped.startswith("let ") or stripped.startswith("var "):
                if "=" in stripped:
                    lhs = stripped.split("=", 1)[0].strip().split()
                    if len(lhs) >= 2:
                        imports.append(lhs[1].split(".")[0])
        complexity += stripped.count("if ") + stripped.count("else") + stripped.count("for ") + stripped.count("while ")
    return symbols, imports, complexity


def analyze_file(file_path: str, project_root: str) -> dict:
    file_path = str(Path(file_path))
    extension = Path(file_path).suffix.lower()
    rel = _rel_path(file_path, project_root)
    result = {
        "file": rel,
        "hash": "",
        "loc": 0,
        "size_bytes": 0,
        "line_count": 0,
        "encoding": "utf-8",
        "language": _language_for_extension(extension) or "unknown",
        "extension": extension,
        "group": classify_group(file_path, project_root),
        "purpose": "",
        "role": "",
        "read_hint": "",
        "human_languages": [],
        "symbols": [],
        "imports": [],
        "complexity_score": 0,
        "weight": 1,
        "error": False,
        "error_message": None,
    }

    try:
        fp = Path(file_path)
        if not fp.exists() or not fp.is_file():
            return result
        _st = fp.stat()
        result["size_bytes"] = _st.st_size
        result["mtime"] = _st.st_mtime
        result["hash"] = get_file_hash(file_path)
        try:
            raw = fp.read_text(encoding="utf-8", errors="ignore")
        except Exception as exc:
            result["error"] = True
            result["error_message"] = str(exc)
            return result
        if raw.startswith("\ufeff"):
            raw = raw.lstrip("\ufeff")

        if extension in SUPPORTED_EXTENSIONS:
            lines = split_lines(raw)
            result["line_count"] = len(lines)
            result["loc"] = count_loc(lines, extension)
            if extension == ".py":
                symbols, imports, complexity = _extract_python_symbols(raw)
            else:
                symbols, imports, complexity = _extract_symbols_with_regex(raw, extension)
            if TREE_SITTER_AVAILABLE and extension in {".js", ".jsx", ".ts"}:
                parser_symbols, parser_imports, parser_complexity = _extract_symbols_with_parser(raw, extension)
                if parser_symbols:
                    symbols = parser_symbols
                if parser_imports:
                    imports = parser_imports
                if parser_complexity:
                    complexity = parser_complexity
            result["symbols"] = symbols
            result["imports"] = list(dict.fromkeys(imports))
            result["complexity_score"] = complexity
        else:
            lines = split_lines(raw)
            result["line_count"] = len(lines)
            result["loc"] = len([line for line in lines if line.strip()])
        result["purpose"] = _infer_purpose(rel, result["group"], result["symbols"])
        result["role"] = result["purpose"]
        result["read_hint"] = _read_hint(result["group"], result["loc"], result["symbols"])
        result["human_languages"] = _human_language_hints(raw[:20000])
        result["weight"] = _file_weight(result["group"], result["loc"], result["complexity_score"], rel)
    except Exception as exc:
        result["error"] = True
        result["error_message"] = str(exc)
    return result


def _cache_path(project_root: str, file_path: str) -> Path:
    project_root = Path(project_root).resolve()
    rel = Path(file_path).resolve().relative_to(project_root)
    cache_file = Path(project_root) / CACHE_DIR_NAME / f"{rel.as_posix()}.json"
    return cache_file


def write_file_cache(file_path: str, project_root: str) -> dict:
    # TOOLA-50MUSE r3: canonical gate (same predicate as _update_file_cache_locked).
    # The input basename can be a symlink alias; _cache_path/analyze_file resolve
    # to the real target, so the gate must ask about that target too -- else the
    # IPC sidecar is regenerated under its canonical name behind a skipped alias.
    canonical = Path(file_path).resolve()
    if not _should_scan_file(canonical, project_root):
        return {
            "file": _rel_path(canonical, project_root),
            "skipped": True,
            "reason": "ignored_by_project_map_filter",
        }
    cache_file = _cache_path(project_root, file_path)
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    # F8: Wrap analyze_file - errors must not crash the whole cache pipeline
    try:
        metadata = analyze_file(file_path, project_root)
    except Exception as _exc:
        import logging as _log_wfc
        _log_wfc.warning(f"write_file_cache: analyze_file failed for {file_path}: {_exc}")
        metadata = {
            "file": _rel_path(file_path, project_root),
            "error": True,
            "error_message": str(_exc),
        }
    # F18: temp + fsync + replace, so a crash mid-write keeps the previous sidecar
    # instead of leaving a torn one for build_index to report.
    payload = json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8")
    search_snapshots._atomic_write(cache_file, payload)
    return metadata


def remove_file_cache(file_path: str, project_root: str) -> bool:
    try:
        cache_file = _cache_path(project_root, file_path)
    except Exception:
        return False
    if cache_file.exists():
        cache_file.unlink()
        for parent in cache_file.parents:
            if parent == Path(project_root).resolve() / CACHE_DIR_NAME:
                break
            try:
                parent.rmdir()
            except OSError:
                break
        return True
    return False


def _new_index_skeleton(project_root: Path) -> dict:
    return {
        "schema_version": MAP_SCHEMA_VERSION,
        "project_root": str(project_root),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "files": {},
        "functions": {},
        "classes": {},
        "entrypoints": [],
        "groups": {},
        "hotspots": [],
    }


def _index_file_entry(data: dict) -> dict:
    """Projection of one file's cache JSON into an INDEX 'files' entry. Shared by the full
    build_index and the incremental single-file update so both emit byte-identical entries
    (CAN-039 D5 anti-drift: one source of truth, no delta divergence)."""
    return {
        "hash": data.get("hash"),
        "mtime": data.get("mtime"),
        "loc": data.get("loc"),
        "line_count": data.get("line_count"),
        "size_bytes": data.get("size_bytes"),
        "encoding": data.get("encoding"),
        "language": data.get("language"),
        "extension": data.get("extension"),
        "group": data.get("group"),
        "purpose": data.get("purpose"),
        "role": data.get("role"),
        "read_hint": data.get("read_hint"),
        "human_languages": data.get("human_languages", []),
        "weight": data.get("weight"),
        "complexity_score": data.get("complexity_score"),
        "symbols_count": len(data.get("symbols", [])),
        "imports": data.get("imports", [])[:20],
    }

def _index_register_symbols(index: dict, rel: str, data: dict) -> None:
    """Append this file's function/class refs + entrypoint flag into the index (shared).

    P19 (2026-10-03, revised 2026-10-03): the first P19 revision also
    registered methods (qualified ``Class.name`` + a bare-name key) and
    global_constants (into ``classes``). Both were REVERTED at the root:

    * ``global_constant`` in the shared ``classes`` map broke two INDEX
      contracts at once: query_index answers a content token via
      ``matched_via ['symbol']`` instead of the blob scan (the
      test_query_index_commit_b contract), and validate_symbols diffs the
      file's AST FunctionDef/ClassDef names against INDEX functions+classes
      -- a constant is indexed but never AST-found, so a NEW file whose only
      symbol is a constant reported ``symbols_removed: ['TOK']`` and
      write_transaction auto-reverted a good write
      (test_incremental_index_and_snapshot BATCH_VERIFY_FAILED_AUTO_REVERT).
    * methods under qualified ``Class.name`` keys hit the same comparator
      asymmetry: validate_symbols extracts bare method names, so any method
      rename would report the stale qualified key as "removed".

    find_symbol still answers methods/constants: its INDEX source falls
    through to a bounded, drift-scoped regex scan whose def patterns already
    match indented ``def`` (methods) and ``NAME = ...`` (constants), and a
    same-file unqualified fallback resolves bare method names against
    qualified ``Class.name`` index keys without writing anything into the
    shared maps. The shared maps keep HEAD granularity: top-level functions
    and classes only.
    """
    for symbol in data.get("symbols", []):
        name = symbol.get("name")
        typ = symbol.get("type")
        if not name or not typ:
            continue
        ref = {
            "file": rel,
            "line_start": symbol.get("line_start"),
            "line_end": symbol.get("line_end"),
        }
        if typ == "function":
            index["functions"].setdefault(name, []).append(ref)
        elif typ == "class":
            index["classes"].setdefault(name, []).append(ref)
    if data.get("group") == "entrypoint":
        index["entrypoints"].append(rel)
def _index_finalize_aggregates(index: dict) -> None:
    """(Re)compute groups + hotspots from index['files'] in memory (no disk I/O). Shared by
    the full build and the incremental patch so aggregates never drift between the two."""
    groups: dict[str, dict] = {}
    for file_info in index["files"].values():
        group = file_info.get("group") or "unknown"
        groups.setdefault(group, {"files": 0, "loc": 0})
        groups[group]["files"] += 1
        groups[group]["loc"] += file_info.get("loc") or 0
    index["groups"] = groups
    index["hotspots"] = [
        {"file": rel, "loc": info.get("loc"), "complexity_score": info.get("complexity_score"), "group": info.get("group")}
        for rel, info in sorted(
            index["files"].items(),
            key=lambda item: ((item[1].get("complexity_score") or 0), (item[1].get("loc") or 0)),
            reverse=True,
        )[:20]
    ]


def build_index(project_root: str, timeout_s: float | None = None, watchdog=None) -> dict:
    # Explicit cache assembly is progress-watchdog governed. timeout_s remains a
    # compatibility argument but is not a work ceiling for large repositories.
    project_root = Path(project_root).resolve()
    cache_root = project_root / CACHE_DIR_NAME
    index = _new_index_skeleton(project_root)

    if not cache_root.exists():
        return index

    # F9: Collect corrupt cache files instead of silently skipping
    _corrupt_cache_files: list[str] = []
    cache_files = list(_iter_cache_json_files(cache_root))
    if watchdog:
        watchdog.progress("build_index", completed=0, total=len(cache_files))
    for position, json_file in enumerate(cache_files, 1):
        if watchdog:
            watchdog.progress("build_index", completed=position, total=len(cache_files),
                              detail=str(json_file.relative_to(cache_root)))
        # F19: the reindex prune keeps non-sidecar JSON (flag_*.json, ...) as
        # infrastructure, so parsing it here reported the same file as a corrupt
        # sidecar on every build.
        if not _is_sidecar_rel(json_file.relative_to(cache_root).as_posix()):
            continue
        try:
            data = json.loads(json_file.read_text(encoding="utf-8"))
        except Exception as _exc:
            import logging as _log_bi
            _log_bi.warning(f"build_index: corrupt cache file {json_file}: {_exc}")
            _corrupt_cache_files.append(str(json_file))
            continue
        rel = data.get("file")
        if not rel:
            continue
        # TOOLA-50MUSE round 2 (2026-11-29): a sidecar captured BEFORE an
        # exclusion existed (watcher IPC, newly ignored trees) must not ride
        # back into INDEX on every rebuild. Ask the SAME scan gate the walks
        # ask; drop the stale sidecar so it cannot return. The error-sidecar
        # disclosure branch below stays as-is.
        if not _should_scan_file(project_root / rel, project_root):
            try:
                json_file.unlink()
            except OSError:
                pass
            continue
        if data.get("error") or not data.get("hash"):
            index.setdefault("snapshot_omitted_files", {})[rel] = str(
                data.get("error_message") or "capture returned no hash")
            continue
        index["files"][rel] = _index_file_entry(data)
        _index_register_symbols(index, rel, data)

    _index_finalize_aggregates(index)
    index["corrupt_cache_files"] = _corrupt_cache_files

    _write_index_atomic(project_root, index)
    return index


def ensure_minimal_index(project_root: str) -> dict:
    """Seed INDEX.json from existing cache sidecars (or an empty skeleton).

    Does NOT walk the source tree and does NOT call generate_project_map.
    Used by write_fix when a project has no INDEX after a restart or a
    first write_new_file that was killed before cache update finished.
    """
    root = Path(project_root).resolve()
    cache_root = root / CACHE_DIR_NAME
    idx_path = cache_root / INDEX_FILENAME
    if idx_path.exists():
        return {"ok": True, "seeded": False, "path": str(idx_path)}
    cache_root.mkdir(parents=True, exist_ok=True)
    index = build_index(str(root))
    return {
        "ok": True,
        "seeded": True,
        "path": str(idx_path),
        "files": len((index or {}).get("files") or {}),
    }
def _index_apply_patch(index: dict, cache_data: dict, removed: bool) -> None:
    """Apply ONE file patch to the in-memory INDEX dict. No I/O.

    Extracted from update_index_incremental so N patches can be applied in
    memory, then finalized (aggregates + single write) once. This fixes the
    N+1 problem where _reconcile_external_files called
    update_index_incremental in a loop: N full INDEX rewrites (O(N*M)).
    Batch apply is O(N+M).
    """
    rel = cache_data.get("file") if isinstance(cache_data, dict) else None
    if not rel:
        return
    index.setdefault("functions", {})
    index.setdefault("classes", {})
    index.setdefault("entrypoints", [])

    # Remove any prior entry/refs for this file (tolerate slash-variant keys defensively).
    rel_variants = {rel, rel.replace("\\", "/"), rel.replace("/", "\\")}
    for key in list(index["files"].keys()):
        if key in rel_variants:
            index["files"].pop(key, None)

    def _drop_refs(name_map: dict) -> None:
        for name in list(name_map.keys()):
            kept = [r for r in name_map[name] if r.get("file") not in rel_variants]
            if kept:
                name_map[name] = kept
            else:
                name_map.pop(name, None)

    _drop_refs(index["functions"])
    _drop_refs(index["classes"])
    index["entrypoints"] = [e for e in index["entrypoints"] if e not in rel_variants]

    # Failed captures are quarantined consistently with build_index. A later
    # successful capture or source removal clears the omission.
    omitted = index.setdefault("snapshot_omitted_files", {})
    for key in rel_variants:
        omitted.pop(key, None)
    if not removed:
        if cache_data.get("error") or not cache_data.get("hash"):
            omitted[rel] = str(cache_data.get("error_message") or "capture returned no hash")
        else:
            index["files"][rel] = _index_file_entry(cache_data)
            _index_register_symbols(index, rel, cache_data)
    if not omitted:
        index.pop("snapshot_omitted_files", None)
def update_index_incremental(project_root, cache_data: dict, *, removed: bool = False) -> dict:
    """Patch INDEX.json for ONE changed file WITHOUT re-reading the whole cache tree.

    Thin wrapper over update_index_batch: a single update is a one-element batch.
    One implementation serves both paths, so the N+1 defect class (calling this
    in a loop for N full INDEX rewrites) cannot reappear -- loops must call
    update_index_batch directly.

    The old design called build_index() on every write, which re-reads every cached JSON
    (minutes on a 29k-file repo -> writers fell back to native edits). Here we load the
    existing INDEX, drop the changed file's entry + its function/class refs + entrypoint
    flag, re-add them from `cache_data` (the freshly written cache JSON, unless removed),
    then recompute the aggregates in memory. Cost is O(changed) disk + O(symbols) memory,
    not O(repo) disk.

    Correctness: the per-file projection and the aggregate recomputation reuse the SAME
    helpers as build_index (_index_file_entry / _index_register_symbols /
    _index_finalize_aggregates), so an incrementally-patched INDEX is byte-identical to a
    full rebuild for the same cache state. If the INDEX is missing/corrupt we fall back to
    a full build_index so first-write and recovery paths stay correct.
    """
    return update_index_batch(project_root, [(cache_data, removed)])


def update_index_batch(project_root, updates: list) -> dict:
    """Apply N file patches with ONE INDEX load + ONE finalize + ONE write.

    Batch version of update_index_incremental. Fixes the N+1 problem in
    _reconcile_external_files: instead of N full INDEX rewrites (O(N*M)),
    all patches are applied in memory, then finalized once (O(N+M)).

    updates: list of (cache_data, removed) tuples.
    """
    project_root = Path(project_root).resolve()
    idx_path = project_root / CACHE_DIR_NAME / INDEX_FILENAME
    if not updates:
        try:
            return json.loads(idx_path.read_text(encoding="utf-8"))
        except Exception:
            return build_index(str(project_root))
    for cache_data, _removed in updates:
        rel = cache_data.get("file") if isinstance(cache_data, dict) else None
        if not rel:
            return build_index(str(project_root))
    try:
        index = json.loads(idx_path.read_text(encoding="utf-8"))
        if not isinstance(index.get("files"), dict):
            raise ValueError("INDEX missing files map")
    except Exception:
        return build_index(str(project_root))
    for cache_data, removed in updates:
        _index_apply_patch(index, cache_data, removed)
    index["generated_at"] = datetime.now().isoformat(timespec="seconds")
    _index_finalize_aggregates(index)
    index.setdefault("corrupt_cache_files", [])
    _write_index_atomic(project_root, index)
    return index
def _should_scan_file(file_path: Path, project_root: str | Path | None = None) -> bool:
    # TOOLA F-C10 LOOP FIX stage 1: when a snapshot publish has pinned this
    # root's ignore overlay for its gate loop, ask _skip_reason with the pinned
    # (skips, unskips) pair instead of re-statting .orchestrator_ignore +
    # .gitignore per record. Outside a pinned publish the call is unchanged.
    pins = getattr(_publish_ignore_pin, "pins", None)
    pinned = pins.get(str(project_root)) if (pins and project_root is not None) else None
    if pinned is not None:
        return _skip_reason(file_path, project_root, _pinned_overlay=pinned) is None
    return _skip_reason(file_path, project_root) is None


def _write_project_map_markdown(project_root: Path, index: dict) -> None:
    lines = [
        "# Project Map",
        "",
        f"- Schema: {index.get('schema_version')}",
        f"- Generated: {index.get('generated_at')}",
        f"- Root: `{index.get('project_root')}`",
        f"- Files indexed: {len(index.get('files', {}))}",
        "",
        "## Groups",
        "",
    ]
    for group, info in sorted(index.get("groups", {}).items()):
        lines.append(f"- `{group}`: {info.get('files', 0)} files, {info.get('loc', 0)} LOC")

    lines.extend(["", "## Entrypoints", ""])
    for rel in index.get("entrypoints", []):
        purpose = index.get("files", {}).get(rel, {}).get("purpose", "")
        lines.append(f"- `{rel}`: {purpose}")

    lines.extend(["", "## Hotspots", ""])
    for item in index.get("hotspots", [])[:10]:
        lines.append(
            f"- `{item.get('file')}`: complexity {item.get('complexity_score')}, "
            f"{item.get('loc')} LOC, group `{item.get('group')}`"
        )

    lines.extend(["", "## Agent Usage", ""])
    lines.append("- Start with `.orchestrator_cache/INDEX.json` for routing.")
    lines.append("- Prefer `PROJECT_CONTEXT.md` for a compact route guide before opening source.")
    lines.append("- Use function/class refs to call `read_file_range` only on the needed line span.")
    lines.append("- Use per-file cache JSON for imports, purpose, and symbol details before opening source.")
    (project_root / "PROJECT_MAP.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_project_context_markdown(project_root: Path, index: dict) -> None:
    files = index.get("files", {})
    lines = [
        "# Project Context",
        "",
        "This file is generated for CA routing. Read it before opening source files.",
        "",
        f"- Root: `{index.get('project_root')}`",
        f"- Generated: {index.get('generated_at')}",
        f"- Files indexed: {len(files)}",
        "",
        "## First Actions",
        "",
        "1. `cache_status` -> `get_project_summary` -> (if has_session_log) `get_usage_stats`",
        "2. Navigate: `find_symbol(name)` -> lay range_id -> `read_file_range` (<=200 lines)",
        "3. KHONG doc `.orchestrator_cache/INDEX.json` raw -- dung tool query",
        "4. Sau write: `validate_file` -> `cache_delta`",
        "",
        "## Search Routing",
        "",
        "| Goal | Tool | Use search_code when |",
        "|------|------|----------------------|",
        "| Find function/class def | `find_symbol` | find_symbol misses |",
        "| Filter files by group/LOC | `query_index` | -- |",
        "| Find callers/imports | `search_code` | always valid |",
        "| Regex pattern search | `search_code` | always valid |",
        "",
        "Guardrail: NOT first tool in session -- NOT replacing find_symbol for defs -- escape `.()+-` in regex",
        "",
        "## Groups",
        "",
    ]
    for group, info in sorted(index.get("groups", {}).items()):
        lines.append(f"- `{group}`: {info.get('files', 0)} files, {info.get('loc', 0)} LOC")

    lines.extend(["", "## Highest Value Files", ""])
    ranked = sorted(
        files.items(),
        key=lambda item: ((item[1].get("weight") or 0), (item[1].get("complexity_score") or 0), (item[1].get("loc") or 0)),
        reverse=True,
    )
    for rel, info in ranked[:20]:
        lines.append(
            f"- `{rel}` | group `{info.get('group')}` | lang `{info.get('language')}` | "
            f"LOC {info.get('loc')} | weight {info.get('weight')}: {info.get('read_hint')}"
        )

    lines.extend(["", "## Entrypoints", ""])
    for rel in index.get("entrypoints", []):
        info = files.get(rel, {})
        lines.append(f"- `{rel}`: {info.get('purpose', '')}")

    lines.extend(["", "## Hotspots", ""])
    for item in index.get("hotspots", [])[:10]:
        lines.append(
            f"- `{item.get('file')}`: complexity {item.get('complexity_score')}, "
            f"{item.get('loc')} LOC, group `{item.get('group')}`"
        )

    lines.extend(["", "## Deterministic Rules", ""])
    lines.append("- No internal AI/model/proxy tools are required.")
    lines.append("- No crawler tools are part of this workflow.")
    lines.append("- Preserve human-language text unless the user requests rewriting or translation.")
    lines.append("- Treat files over 500 LOC as large: read symbols or bounded ranges first.")
    lines.append("- Never read `.orchestrator_cache/INDEX.json` raw -- use `get_project_summary` or `query_index`.")
    lines.append("- Use `find_symbol` before `read_file_range` for large files (>500 LOC).")
    (project_root / PROJECT_CONTEXT_FILENAME).write_text("\n".join(lines) + "\n", encoding="utf-8")


def summarize_index(index: dict) -> dict:
    project_root = Path(index.get("project_root", ""))
    return {
        "schema_version": index.get("schema_version"),
        "project_root": index.get("project_root"),
        "generated_at": index.get("generated_at"),
        "index_path": str(project_root / CACHE_DIR_NAME / INDEX_FILENAME) if project_root else "",
        "project_map_path": str(project_root / "PROJECT_MAP.md") if project_root else "",
        "project_context_path": str(project_root / PROJECT_CONTEXT_FILENAME) if project_root else "",
        "files_indexed": len(index.get("files", {})),
        "functions_indexed": len(index.get("functions", {})),
        "classes_indexed": len(index.get("classes", {})),
        "groups": index.get("groups", {}),
        "entrypoints": index.get("entrypoints", []),
        "hotspots": index.get("hotspots", [])[:10],
        **({"snapshot_omitted_files": dict(index["snapshot_omitted_files"])}
           if index.get("snapshot_omitted_files") else {}),
    }


import threading as _threading

_PMAP_LOCKS: dict = {}
_PMAP_GUARD = _threading.Lock()


def _pmap_lock(project_root) -> "_threading.RLock":
    """R49 (2026-08-12): per-project reentrant lock serializing full cache rebuilds.
    Concurrent generate/refresh of the SAME project race on unlink/rmdir of the shared
    .orchestrator_cache tree -> FILE_ACCESS_DENIED (surfaced under stress: N agents
    calling refresh_project_map at once). Reentrant so refresh->generate on one thread
    does not self-deadlock; keyed per project so different projects stay parallel."""
    key = str(project_root)
    with _PMAP_GUARD:
        lk = _PMAP_LOCKS.get(key)
        if lk is None:
            lk = _threading.RLock()
            _PMAP_LOCKS[key] = lk
        return lk


def _reindex_from_disk(project_root: Path, watchdog=None) -> dict:
    """Authoritative reconcile: rebuild the whole cache tree + INDEX from disk, so both
    reflect the CURRENT on-disk content — including files changed/deleted OUTSIDE [A]'s
    write pipeline (native edit / git checkout / IDE). Wiping the non-preserved cache
    first is what reconciles external DELETES (build_index only retains entries whose
    cache JSON still exists), while the re-scan re-captures external EDITS. Returns the
    freshly built INDEX; does NOT touch markdown or the snapshot (callers own those).

    This is O(repo) by nature — that is the intended cost of the periodic full refresh and
    of generate_project_map, both of which delegate here so the two paths never drift.
    Runs under the reentrant per-project lock (safe to nest inside generate_project_map)."""
    project_root = Path(project_root).resolve()
    with _pmap_lock(project_root):
        cache_root = project_root / CACHE_DIR_NAME

        # R84: SCAN FIRST, PRUNE AFTER — never wipe before the rebuild succeeds.
        # The old order emptied the cache and only then started an O(repo) scan, so
        # any failure in between (deadline, proxy cap, crash) left the project with
        # LESS cache than it started with, and every retry destroyed a bit more while
        # never reaching build_index. Observed on ToolQ: repeated generate attempts,
        # sidecars on disk, INDEX.json never written, write_fix blocked indefinitely.
        # Rewriting each sidecar in place and deleting only what the scan did not
        # produce reconciles external deletes exactly as before, but a partial run now
        # degrades to a stale cache instead of no cache.
        written: set[str] = set()
        scanned = 0
        for root, dirs, files in os.walk(project_root):
            dirs[:] = [d for d in dirs if not should_skip_dir_path(Path(root) / d, project_root)]

            for fn in files:
                scanned += 1
                if watchdog:
                    watchdog.progress("project_walk", completed=scanned,
                                      detail=str(Path(root) / fn))
                fp = Path(root) / fn
                if _should_scan_file(fp, project_root):
                    write_file_cache(str(fp), str(project_root))
                    try:
                        written.add(_cache_path(str(project_root), str(fp))
                                    .relative_to(cache_root).as_posix())
                    except Exception:
                        pass

        if cache_root.exists():
            for path in sorted(cache_root.rglob("*"), reverse=True):
                rel = path.relative_to(cache_root).as_posix()
                if _cache_path_is_preserved(rel) or rel in written:
                    continue
                if path.is_file():
                    # Cache infrastructure (INDEX.json and friends) has no source
                    # counterpart; build_index below asks the same matcher.
                    if not _is_sidecar_rel(rel):
                        continue
                    try:
                        path.unlink()
                    except OSError:
                        pass
                elif path.is_dir():
                    try:
                        path.rmdir()
                    except OSError:
                        pass

        return build_index(str(project_root), watchdog=watchdog)


def generate_project_map(project_path: str, watchdog=None) -> dict:
    project_root = Path(project_path).resolve()
    if not project_root.exists() or not project_root.is_dir():
        raise FileNotFoundError(f"Project path not found: {project_path}")

    with _pmap_lock(project_root):
        index = _reindex_from_disk(project_root, watchdog=watchdog)
        _write_project_map_markdown(project_root, index)
        _write_project_context_markdown(project_root, index)
        snapshot_id = _publish_search_snapshot(project_root, index, watchdog=watchdog)
        summary = summarize_index(index)
        summary["snapshot_id"] = snapshot_id
        return summary


def refresh_project_map(project_path: str, watchdog=None) -> dict:
    # R49: refresh IS a full rebuild. generate_project_map already deletes the cache
    # before rebuilding, so the old separate delete loop here was redundant AND a second
    # concurrent collision point. Delegate under the same per-project lock.
    return generate_project_map(project_path, watchdog=watchdog)


# Per-write snapshot uses the O(changed) walk-avoidance fast path (see publish_snapshot).
# Every _SNAPSHOT_FULL_REFRESH_EVERY writes we force one authoritative full walk instead, so
# any file changed OUTSIDE the write pipeline (external editor, git checkout) is reconciled
# with a bounded staleness window rather than never. Counter is advisory; a benign race only
# shifts which write does the full walk.
_SNAPSHOT_WRITE_COUNTER: dict[str, int] = {}
_SNAPSHOT_FULL_REFRESH_EVERY = 50
_SNAPSHOT_GC_COUNTER: dict[str, int] = {}
_SNAPSHOT_GC_EVERY = 10
# Throttle for the per-write full-tree external-edit reconcile in
# _update_file_cache_locked. The reconcile catches files changed OUTSIDE the
# write pipeline, but os.walk(project_root) on every write makes each write
# pay O(tree) while holding the per-project write semaphore. Timestamps are
# advisory; a benign race only shifts which write does the walk.
# Env ORCH_RECONCILE_THROTTLE_S (default 30.0); 0/negative = always run.
_RECONCILE_LAST_RUN: dict[str, float] = {}


def _reconcile_throttle_due(project_root: Path) -> bool:
    """True when a full-tree external-edit reconcile is due for this root."""
    try:
        interval = float(os.environ.get("ORCH_RECONCILE_THROTTLE_S", 30.0))
    except (TypeError, ValueError):
        interval = 30.0
    if interval <= 0:
        return True
    key = os.path.normcase(str(project_root))
    now = time.monotonic()
    if now - _RECONCILE_LAST_RUN.get(key, 0.0) < interval:
        return False
    _RECONCILE_LAST_RUN[key] = now
    return True


def _volatile_skip_roots() -> list:
    """Roots where a full-tree reconcile/index walk is never worth its cost.

    Live temp directories churn constantly (other processes create/delete files
    outside the write pipeline), so the mapper cache is always stale there and
    every full walk re-hashes the whole tree. Measured 2026-10-08: a full
    _reconcile_external_files walk costs 62.44s per ~3.9k files; Temp (10k+
    files, always dirty) wedged one write for 6+ minutes while holding the
    per-project semaphore. Env ORCH_RECONCILE_SKIP_ROOTS adds extra
    semicolon-separated roots.
    """
    roots = []
    for cand in (os.environ.get("TEMP"), os.environ.get("TMP"), r"C:\Windows\Temp"):
        if cand and cand.strip():
            roots.append(cand.strip())
    for part in os.environ.get("ORCH_RECONCILE_SKIP_ROOTS", "").split(";"):
        part = part.strip()
        if part:
            roots.append(part)
    return roots


def _is_volatile_root(root: Path) -> bool:
    """True when root is inside a volatile skip root (Temp etc.)."""
    # TEST SEAM (2026-10-15): ORCH_RECONCILE_FORCE_FULL=1 bypasses the volatile
    # check so tests can exercise the full snapshot/INDEX pipeline on tmp dirs
    # (which live under %TEMP% and would otherwise hit the early-return in
    # _update_file_cache_locked). Production behavior is unchanged: the variable
    # is never set outside tests.
    if os.environ.get("ORCH_RECONCILE_FORCE_FULL") == "1":
        return False
    try:
        resolved = os.path.normcase(str(root.resolve()))
    except OSError:
        resolved = os.path.normcase(str(root))
    for cand in _volatile_skip_roots():
        try:
            norm = os.path.normcase(str(Path(cand).resolve()))
        except OSError:
            norm = os.path.normcase(cand)
        if not norm:
            continue
        if resolved == norm or resolved.startswith(norm + os.sep):
            return True
    return False

def _snapshot_needs_full_refresh(project_root: Path) -> bool:
    key = os.path.normcase(str(project_root))
    n = _SNAPSHOT_WRITE_COUNTER.get(key, 0) + 1
    _SNAPSHOT_WRITE_COUNTER[key] = n
    return (n % _SNAPSHOT_FULL_REFRESH_EVERY) == 0


def _snapshot_should_gc(project_root: Path) -> bool:
    key = os.path.normcase(str(project_root))
    n = _SNAPSHOT_GC_COUNTER.get(key, 0) + 1
    _SNAPSHOT_GC_COUNTER[key] = n
    return (n % _SNAPSHOT_GC_EVERY) == 1  # run on the 1st publish of each project, then every 10th


def _reconcile_external_files(project_root: Path, index: dict, changed_paths: dict, watchdog=None) -> dict:
    """Discover drift with P10s stat-gated hash; isolate failed file captures.

    Discovery walks the selected root, but warm unchanged sources are not read.
    P10s same-inode/size/mtime rewrite boundary applies here too. Failed captures
    are excluded from INDEX and the snapshot with their reasons retained; storage
    and publication failures still propagate instead of claiming a valid snapshot.

    Batch optimization: changed files are collected during the walk, then applied
    via update_index_batch (ONE INDEX load + ONE finalize + ONE write) instead
    of update_index_incremental per file (N full rewrites, O(N*M)). This is the
    fix for the N+1 INDEX update bottleneck: O(N+M) instead of O(N*M).
    """
    known = index.get("files", {})
    seen = set()
    pending_updates = []

    def check_deadline():
        if watchdog:
            watchdog.checkpoint("external_reconcile")

    def walk_error(error):
        raise error

    scanned = 0
    for walk_root, dirs, files in os.walk(project_root, onerror=walk_error, followlinks=False):
        check_deadline()
        dirs[:] = [d for d in dirs if not should_skip_dir_path(Path(walk_root) / d, project_root)
                   and not (Path(walk_root) / d).is_symlink()]
        for name in files:
            scanned += 1
            if watchdog:
                watchdog.progress("external_reconcile", completed=scanned,
                                  detail=str(Path(walk_root) / name))
            check_deadline()
            path = Path(walk_root) / name
            if path.is_symlink() or not _should_scan_file(path, project_root):
                continue
            rel = _rel_path(str(path), str(project_root))
            seen.add(rel)
            prior = known.get(rel, {})
            if rel in changed_paths:
                continue
            try:
                stat = path.stat()
                unchanged = (
                    prior.get("hash") == get_file_hash_stat_gated(path)
                    and prior.get("size_bytes") == stat.st_size
                    and abs(float(prior.get("mtime") or 0) - stat.st_mtime) <= 1e-6)
            except OSError:
                # Let the capture path record a source-read failure as an error
                # sidecar. Cache-storage failures from that writer still propagate.
                unchanged = False
            if unchanged:
                continue
            metadata = write_file_cache(str(path), str(project_root))
            # A failed capture is absent from this snapshot, not stale content
            # borrowed from the previous generation. Keep the error sidecar so
            # rebuilds preserve disclosure, and retry the source on later writes.
            pending_updates.append((metadata, False))
            failed = bool(metadata.get("error") or not metadata.get("hash"))
            changed_paths[rel] = "removed" if failed else "modified"
    for rel in (set(known) | set(index.get("snapshot_omitted_files", {}))) - seen:
        check_deadline()
        remove_file_cache(str(project_root / rel), str(project_root))
        pending_updates.append(({"file": rel}, True))
        changed_paths[rel] = "removed"
    # Single batch INDEX update: O(N+M) instead of O(N*M) per-file rewrites.
    if pending_updates:
        index = update_index_batch(project_root, pending_updates)
    return index


def _snapshot_pending_changes(project_root: Path, index: dict, changed_paths: dict) -> tuple[dict, dict]:
    """Retry from the last PUBLISHED generation, not only the already-updated INDEX.

    Cache writes may succeed before publication fails. On retry disk and INDEX
    then agree, but CURRENT still needs those captures/removals. Preserve the
    previous generation until normal publication validators accept the repair.

    Returns (changed_paths, index): the TOOLA-50MUSE migration sweep may drop
    now-excluded INDEX entries (watcher IPC), so the caller must use the
    returned INDEX for the publish that follows.
    """
    # TOOLA-50MUSE migration (2026-11-29, round 2): an INDEX entry the scan
    # gate now EXCLUDES (e.g. the watcher-IPC family) must leave INDEX AND
    # manifest on the next write, not wait for the throttled external reconcile.
    # CURRENT-INDEPENDENT: this sweep runs BEFORE the pin below, so a persisted
    # pre-fix INDEX with NO CURRENT is cleaned too (the first full-walk publish
    # then sees equal sets). Bounded by the INDEX size, same cost class as the
    # drift loops below.
    excluded = [rel for rel in list(index.get("files", {}))
                if not _should_scan_file(project_root / rel, project_root)]
    if excluded:
        for rel in excluded:
            remove_file_cache(str(project_root / rel), str(project_root))
            changed_paths[rel] = "removed"
        index = update_index_batch(project_root, [({"file": rel}, True) for rel in excluded])
    try:
        with search_snapshots.pin_current_snapshot(
                project_root, deadline_at=time.monotonic() + _publish_snapshot_deadline_seconds()) as pin:
            records = {r["path"]: r for r in pin.manifest["files"]}
    except search_snapshots.SnapshotUnavailable:
        return changed_paths, index
    for rel, info in index.get("files", {}).items():
        record = records.get(rel)
        if (record is None
                or str(info.get("hash") or "") not in {record.get("index_hash"), record.get("sha256")}
                or info.get("size_bytes") != record.get("size")
                or abs(float(info.get("mtime") or 0) - float(record.get("mtime") or 0)) > 1e-6):
            changed_paths[rel] = "modified"
    for rel in records.keys() - index.get("files", {}).keys():
        changed_paths[rel] = "removed"
    return changed_paths, index


def update_file_cache(file_path: str, project_root: str) -> dict:
    # Serialize discovery, INDEX changes and publication as one project operation.
    with _pmap_lock(Path(project_root).resolve()):
        return _update_file_cache_locked(file_path, project_root)


def _update_file_cache_locked(file_path: str, project_root: str) -> dict:
    """Write/remove ONE file's cache entry, then patch the project INDEX incrementally.

    CAN-039 (decision D5, updated 2026-10-08): the per-file cache write is
    already incremental (write_file_cache / remove_file_cache touch only this file),
    and the INDEX is now patched incrementally too via update_index_incremental()
    -- one patch + one aggregate recompute, O(changed) not O(repo). (Was: full
    rebuild via build_index() on every write.) The incremental patch reuses the
    SAME helpers as build_index (_index_file_entry / _index_register_symbols /
    _index_finalize_aggregates), so a patched INDEX stays byte-identical to a full
    rebuild for the same cache state. If the INDEX is missing/corrupt,
    update_index_incremental falls back to a full build_index.

    CAN-039 invalidation policy (decision D8 = directory-entry): cache validity is
    scoped at the directory level — SKIP_DIRS subtrees are never cached, and a moved/
    deleted directory is reconciled by remove_file_cache + the next full build_index
    (which only retains entries whose cache JSON still exists). A single file change
    invalidates exactly that file's entry; the rebuilt INDEX drops entries for files
    whose cache was removed.
    """
    # TOOLA-50MUSE r3: judge the CANONICAL target, not the input spelling.
    # A symlink alias to museroom/_vm_room_v3.*.json passed the basename gate,
    # then _cache_path/analyze_file resolved it to the canonical IPC path and
    # re-added it to the INDEX. One predicate, asked at the source.
    canonical = Path(file_path).resolve()
    if not canonical.exists() or not _should_scan_file(canonical, project_root):
        removed = remove_file_cache(file_path, project_root)
        metadata = {
            "file": _rel_path(file_path, project_root),
            "skipped": True,
            "cache_removed": removed,
        }
    else:
        metadata = write_file_cache(file_path, project_root)
    resolved_root = Path(project_root).resolve()
    # (b-ext) 2026-10-08: volatile roots skip INDEX/maps/snapshots entirely.
    # The Temp INDEX is 23MB; load + aggregate recompute + write costs 30s+
    # per write and is instantly stale (other processes churn Temp). The
    # per-file cache above still seeds read tokens for write_fix.
    if _is_volatile_root(resolved_root):
        metadata["snapshot_id"] = ""
        metadata["index_skipped_volatile"] = True
        return metadata
    index_existed = (resolved_root / CACHE_DIR_NAME / INDEX_FILENAME).exists()
    # Incremental single-file INDEX patch (was: full build_index on every write, which
    # re-read the entire cache tree — O(repo) disk, minutes on 29k-file repos). Falls back
    # to a full rebuild inside update_index_incremental when the INDEX is missing/corrupt.
    removed = bool(metadata.get("skipped") or metadata.get("cache_removed"))
    index = update_index_incremental(resolved_root, metadata, removed=removed)
    # Snapshot: name the single changed file so publish_snapshot takes the walk-avoidance
    # fast path (O(changed), not O(repo)); periodically force a full walk to catch external
    # edits. A full walk re-captures the on-disk content of EVERY file, so it is only
    # self-consistent when the INDEX also reflects disk. The incrementally-patched `index`
    # above only knows about THIS write, so a full walk over it raised INDEX/content hash
    # mismatch on an unrelated innocent write whenever any external edit existed anywhere in
    # the repo — a latent crash the periodic refresh was meant to PREVENT, not cause (A30).
    # Reconcile the INDEX from disk FIRST so the authoritative full walk agrees with the
    # re-captured content by construction. (rel_for_snapshot is falsy only defensively;
    # a full walk still needs a disk-consistent INDEX, so reconcile there too.)
    #
    # TOOLA-AHEALTHHUNG-R1: never kick an O(repo) _reindex_from_disk or a 180s
    # snapshot full-walk on the first write that just created INDEX. That path
    # blocked the asyncio loop (write_new_file called this synchronously) and
    # auto-heal killed the process after ~150s of /health timeouts.
    rel_for_snapshot = metadata.get("file")
    full_refresh = bool(rel_for_snapshot) and _snapshot_needs_full_refresh(resolved_root)
    # (c) 2026-10-08: if the client went away mid-walk, abort the index work but
    # keep the already-written file: a cancelled reconcile must not fail the write.
    # (Volatile roots return early above, so no _skip_full_walk check needed here.)
    _index_cancelled = False
    from orchestrator.progress_watchdog import OperationCancelled as _OpCancelled
    if index_existed and (full_refresh or not rel_for_snapshot):
        from orchestrator.progress_watchdog import current_watchdog
        _watchdog = current_watchdog()
        try:
            index = _reindex_from_disk(resolved_root, watchdog=_watchdog)
        except _OpCancelled:
            logging.getLogger(__name__).warning(
                "Full reindex cancelled for %s; index refresh skipped", resolved_root)
            _index_cancelled = True
            metadata["reconcile_cancelled"] = True
        changed_paths = None
    else:
        snapshot_removed = removed or bool(metadata.get("error") or not metadata.get("hash"))
        changed_paths = {rel_for_snapshot: "removed" if snapshot_removed else "modified"} if rel_for_snapshot else None
        if index_existed and changed_paths is not None:
            from orchestrator.progress_watchdog import current_watchdog
            _watchdog = current_watchdog()
            try:
                if _reconcile_throttle_due(resolved_root):
                    index = _reconcile_external_files(resolved_root, index, changed_paths,
                                                      watchdog=_watchdog)
            except _OpCancelled:
                logging.getLogger(__name__).warning(
                    "Reconcile cancelled for %s; index refresh skipped", resolved_root)
                _index_cancelled = True
                metadata["reconcile_cancelled"] = True
            if not _index_cancelled:
                changed_paths, index = _snapshot_pending_changes(resolved_root, index, changed_paths)
    _write_project_map_markdown(resolved_root, index)
    _write_project_context_markdown(resolved_root, index)
    if _index_cancelled:
        metadata["snapshot_id"] = ""
    else:
        try:
            metadata["snapshot_id"] = _publish_search_snapshot(
                resolved_root, index, changed_paths,
                allow_full_walk=index_existed,
                watchdog=locals().get("_watchdog"))
        except _OpCancelled:
            logging.getLogger(__name__).warning(
                "Snapshot publish cancelled for %s", resolved_root)
            metadata["snapshot_id"] = ""
            metadata["reconcile_cancelled"] = True
    if index.get("snapshot_omitted_files"):
        metadata["snapshot_omitted_files"] = dict(index["snapshot_omitted_files"])
    return metadata


def get_cache_status(project_path: str) -> dict:
    project_root = Path(project_path).resolve()
    if not project_root.exists() or not project_root.is_dir():
        return {
            "cache_exists": False,
            "index_exists": False,
            "status": "invalid_project_path",
            "message": f"Project path not found: {project_path}",
        }

    cache_root = project_root / CACHE_DIR_NAME
    index_file = cache_root / INDEX_FILENAME
    if not cache_root.exists() or not index_file.exists():
        return {
            "cache_exists": cache_root.exists(),
            "index_exists": index_file.exists(),
            "status": "not_initialized",
            "message": "Cache is not initialized. Run generate_project_map to create the cache.",
        }

    try:
        modified = index_file.stat().st_mtime
        file_count = sum(1 for _path in _iter_cache_json_files(cache_root))
        return {
            "cache_exists": True,
            "index_exists": True,
            "status": "ok",
            "last_updated": modified,
            "last_updated_iso": datetime.fromtimestamp(modified).isoformat(timespec='seconds'),
            "cache_files": file_count,
            "message": "Cache is initialized.",
        }
    except Exception as exc:
        return {
            "cache_exists": True,
            "index_exists": True,
            "status": "error",
            "message": str(exc),
        }

# ---------------------------------------------------------------------------
# P15 (2026-10-03): search-side reconcile of scoped drift, PROGRESS-GUARANTEED.
#
# Measured live (daemon gen 6287f8eecec9, project 49. CUA): the served search
# snapshot predated 74 files changed OUTSIDE [A], so search_code answered
# count:0 / stale_index:True / inconclusive over code that exists on disk --
# honest, but the tool could not answer the question it was asked, and
# refresh_project_map on a large root is forbidden by rule.
#
# P15 r2 (leader audit, 2026-10-03): the r1 shape was ALL-OR-NOTHING under a
# fixed file-count gate (200). Measured live after the first restart: CUA
# drifted 223 files (agents write natively there all the time), the gate
# answered drift_above_bound forever, and the tool stayed unable to answer. A
# count bound is the wrong shape -- the real constraints are the caller's time
# budget and the bytes read. Both helpers below are therefore BUDGETED, not
# count-gated: reconcile what fits (deletions first -- free of byte cost --
# then in-scope files first, smallest first so a call completes the most
# files), republish, report the residue, and the NEXT call continues from it
# (the probe re-measures, so reconciled files are never redone). Converges in
# a few calls for ANY drift size; never a full repo walk
# (TOOLA-AHEALTHHUNG-R1); never loops within a call (the caller's re-search
# skips the gate via _skip_stale_reconcile).
#
# Two variants, one per index shape:
#   * reconcile_stale_scope_drift -- project HAS an INDEX.json: reuse the write
#     path's per-file machinery (write_file_cache / remove_file_cache /
#     update_index_incremental / _publish_search_snapshot fast path) under
#     _pmap_lock. The publish passes a TRIMMED index (exactly the new manifest's
#     file set) so a PARTIAL reconcile still satisfies the INDEX/manifest
#     set-equality validator and the new generation stays index-authoritative
#     (keeps the P13 snapshot_behind_index probe alive for the residue).
#   * reconcile_search_snapshot_drift -- project has NO INDEX: the search-side
#     snapshot IS the index. Drift is measured MANIFEST-vs-DISK (cache_delta is
#     INDEX-vs-disk and blind here -- with no INDEX every file reads as
#     "added"), then the snapshot is republished incrementally via
#     publish_snapshot(changed_paths=...) with the same include/skip binding
#     search_code._pin_or_create_snapshot uses. Never builds an INDEX (that is
#     generate_project_map's job; the no_index gate below stays).
#
# Measured basis for the budget shape: one write_file_cache +
# update_index_incremental pair on the 49. CUA repo (~3900 indexed files) costs
# ~0.1s in-process, so a 25-30s window reconciles 200+ files on one executor
# worker, inside the search lane's 60s budget; a full _reconcile_external_files
# walk of the same root measured 62.44s, which is exactly what this path must
# never pay. Env overrides: ORCH_SEARCH_RECONCILE_TIME_SECONDS,
# ORCH_SEARCH_RECONCILE_CALL_BYTES, ORCH_SEARCH_RECONCILE_MAX_BYTES (per-file).

SEARCH_RECONCILE_TIME_SECONDS = float(
    os.environ.get("ORCH_SEARCH_RECONCILE_TIME_SECONDS", "30"))
SEARCH_RECONCILE_CALL_BYTES = int(
    os.environ.get("ORCH_SEARCH_RECONCILE_CALL_BYTES", str(256 * 1024 * 1024)))
SEARCH_RECONCILE_MAX_BYTES = int(
    os.environ.get("ORCH_SEARCH_RECONCILE_MAX_BYTES", str(50 * 1024 * 1024)))


def _reconcile_deadline(deadline_at, started: float) -> float:
    """Caller deadline, or a sane default window measured from `started`."""
    if deadline_at is not None:
        return float(deadline_at)
    return started + SEARCH_RECONCILE_TIME_SECONDS


def _reconcile_order(root: Path, rels, priority_scope: str):
    """(out_of_scope, size, path) sort: searched scope first, smallest first."""
    prefix = (priority_scope or "").replace("\\", "/").strip("/")

    def _key(rel: str):
        in_scope = 0
        if prefix and rel != prefix and not rel.startswith(prefix + "/"):
            in_scope = 1
        try:
            size = (root / Path(rel)).stat().st_size
        except OSError:
            size = 0
        return (in_scope, size, rel)

    return sorted(rels, key=_key)


def reconcile_stale_scope_drift(project_root: str, added, modified, deleted,
                                *, deadline_at=None, max_bytes=None,
                                priority_scope: str = "") -> dict:
    """Reconcile a KNOWN drift set (a scoped cache_delta result), budgeted.

    Only files the caller's scoped probe already measured are touched; nothing
    is discovered by walking. Processes deletions first (no byte cost), then
    modified+added in _reconcile_order, until the time or byte budget runs out,
    then republishes ONE snapshot generation covering the processed files.
    ``applied`` is True iff a republish happened (progress was made);
    ``residue_count`` names the drift files NOT served by the new generation --
    the caller must then keep the honest inconclusive answer (a retry continues
    the reconcile). Raises on a hard failure (lock/publish/INDEX) -- the caller
    treats that as "no reconcile happened" and answers inconclusive, never a
    fake clean.
    """
    root = Path(project_root).resolve()
    # No-INDEX gate (leader audit 2026-10-03): this helper reconciles DRIFT on a
    # project that already has an INDEX+snapshot pair. On a project with no INDEX
    # at all, update_index_incremental falls back to a full build_index -- an
    # O(repo) walk the per-call budget does NOT bound by file count (the caller
    # routes no-INDEX projects to reconcile_search_snapshot_drift instead).
    if not (root / CACHE_DIR_NAME / INDEX_FILENAME).is_file():
        return {"applied": False, "reason": "no_index",
                "drift_files": 0, "reconciled_files": 0, "removed_files": 0,
                "residue_count": 0, "duration_ms": 0, "snapshot_id": ""}
    started = time.monotonic()
    deadline = _reconcile_deadline(deadline_at, started)
    byte_budget = SEARCH_RECONCILE_CALL_BYTES if max_bytes is None else int(max_bytes)
    added = [str(p).replace("\\", "/") for p in (added or [])]
    modified = [str(p).replace("\\", "/") for p in (modified or [])]
    deleted = [str(p).replace("\\", "/") for p in (deleted or [])]
    drift_files = len(added) + len(modified) + len(deleted)
    all_drift = deleted + modified + added  # immutable copy for residue math

    def _abs(rel: str) -> str:
        # Drift paths come from cache_delta: project-relative POSIX.
        return str(root / Path(rel))

    with _pmap_lock(root):
        changed_paths = {}
        pending_updates: list = []
        removed_count = 0
        reconciled_files = 0
        bytes_spent = 0
        stopped_reason = "complete"
        index = None

        def _budget_left() -> bool:
            return time.monotonic() < deadline

        # Deletions first: no byte cost, and removing a phantom from the served
        # snapshot is the cheapest honesty win.
        for rel in deleted:
            if not _budget_left():
                stopped_reason = "time_budget"
                break
            abs_path = _abs(rel)
            remove_file_cache(abs_path, str(root))
            pending_updates.append(({"file": rel}, True))
            changed_paths[rel] = "removed"
            removed_count += 1

        if stopped_reason == "complete":
            for rel in _reconcile_order(root, modified + added, priority_scope):
                if not _budget_left():
                    stopped_reason = "time_budget"
                    break
                abs_path = _abs(rel)
                fp = Path(abs_path)
                if not fp.exists() or not _should_scan_file(fp, root):
                    # The probe saw it, but it is gone now or fails the index
                    # gate: treat as a removal so the republish cannot hold its
                    # record. Removals carry no byte cost.
                    remove_file_cache(abs_path, str(root))
                    pending_updates.append(({"file": rel}, True))
                    changed_paths[rel] = "removed"
                    removed_count += 1
                    continue
                size = fp.stat().st_size
                if size > SEARCH_RECONCILE_MAX_BYTES:
                    raise search_snapshots.SnapshotIntegrityError(
                        f"search reconcile refuses oversized file: {rel}")
                if bytes_spent + size > byte_budget:
                    # Smallest-first order means every later file is larger:
                    # no later file can fit either.
                    stopped_reason = "bytes_budget"
                    break
                metadata = write_file_cache(abs_path, str(root))
                pending_updates.append((metadata, False))
                changed_paths[rel] = "modified"
                reconciled_files += 1
                bytes_spent += size

        # Single batch INDEX update: O(N+M) instead of N per-file rewrites.
        # The per-file cache work above was already time/byte-budgeted; the
        # INDEX must reflect it for the publish step below.
        if pending_updates:
            index = update_index_batch(root, pending_updates)

        processed = set(changed_paths)
        residue = [r for r in all_drift if r not in processed]
        if index is None:
            return {"applied": False,
                    "reason": "budget_exhausted" if stopped_reason != "complete" else "empty_drift",
                    "stopped_reason": stopped_reason,
                    "drift_files": drift_files, "reconciled_files": 0,
                    "removed_files": 0, "residue_count": len(residue),
                    "residue_sample": residue[:5],
                    "duration_ms": int((time.monotonic() - started) * 1000),
                    "snapshot_id": ""}

        # The publish validator requires INDEX files == manifest files EXACTLY.
        # A partial reconcile keeps the prior manifest's unprocessed records, so
        # the full INDEX (which includes residue drift) would fail the set check
        # -- trim it to exactly the new manifest's file set. The new manifest
        # set is (prior manifest paths - removed) + modified, which the fast
        # path derives from changed_paths; compute the same set here.
        prior_paths = None
        try:
            # Context-managed: a bare pin_current_snapshot() never released its
            # reader lease, so every reconcile leaked a lease on the generation.
            with search_snapshots.pin_current_snapshot(root) as _pin:
                prior_paths = {
                    str(r.get("path") or "").replace("\\", "/")
                    for r in _pin.manifest.get("files", [])
                }
        except Exception:
            prior_paths = None
        publish_index = index
        if prior_paths is not None:
            manifest_set = (prior_paths | set(changed_paths)) - {
                r for r, kind in changed_paths.items() if kind == "removed"}
            index_files = index.get("files") or {}
            trimmed = {rel: index_files[rel] for rel in manifest_set
                       if rel in index_files}
            if len(trimmed) == len(manifest_set):
                publish_index = dict(index)
                publish_index["files"] = trimmed
            else:
                # A manifest file with no INDEX entry (mixed authoritative
                # state): publish non-authoritative rather than fail the set
                # check; the residue is still reported by the next probe.
                publish_index = None
        _write_project_map_markdown(root, index)
        _write_project_context_markdown(root, index)
        snapshot_id = _publish_search_snapshot(
            root, publish_index, changed_paths, allow_full_walk=False)
        if snapshot_id:
            try:
                with search_snapshots.pin_current_snapshot(root) as _pin:
                    served = {
                        str(r.get("path") or "").replace("\\", "/")
                        for r in _pin.manifest.get("files", [])
                    }
                # Processed-but-not-served is residue too (partial publish), and
                # a processed removal still served did not take effect either.
                residue = [r for r in all_drift if r not in processed]
                for r, kind in changed_paths.items():
                    if kind == "removed" and r in served:
                        residue.append(r)
                    elif kind == "modified" and r not in served:
                        residue.append(r)
            except Exception:
                # The pin itself failed: keep the probe-based residue (already
                # computed above) rather than fail the reconcile report.
                pass
        return {"applied": True, "stopped_reason": stopped_reason,
                "drift_files": drift_files,
                "reconciled_files": reconciled_files,
                "removed_files": removed_count,
                "residue_count": len(residue),
                "residue_sample": residue[:5],
                "duration_ms": int((time.monotonic() - started) * 1000),
                "snapshot_id": snapshot_id}


def reconcile_search_snapshot_drift(project_root: str, *, scope: str = "",
                                    deadline_at=None, max_bytes=None) -> dict:
    """No-INDEX variant: republish the SEARCH-SIDE snapshot for changed paths.

    On a project [A] never indexed, the snapshot published from disk by
    search_code._pin_or_create_snapshot IS the only index. Drift is measured
    against that served manifest (stat-gated on (mtime_ns, size) -- the same
    equality publish_snapshot's reuse path trusts), NOT via cache_delta (which
    compares INDEX against disk and, with no INDEX, reports every file as
    "added" forever). The republish uses publish_snapshot's changed_paths fast
    path with the same include/skip binding _pin_or_create_snapshot uses, so
    the manifest filter cannot drift between the full and incremental paths.
    Never builds an INDEX. Same budget/resume contract as
    reconcile_stale_scope_drift. reason "snapshot_clean" means the served
    snapshot already matches disk -- the caller's 0-hit is a REAL not-found.
    """
    root = Path(project_root).resolve()
    started = time.monotonic()
    deadline = _reconcile_deadline(deadline_at, started)
    byte_budget = SEARCH_RECONCILE_CALL_BYTES if max_bytes is None else int(max_bytes)
    scope_prefix = (scope or "").replace("\\", "/").strip("/")

    if not search_snapshots.current_snapshot_id(root):
        return {"applied": False, "reason": "no_snapshot",
                "drift_files": 0, "reconciled_files": 0, "removed_files": 0,
                "residue_count": 0, "duration_ms": 0, "snapshot_id": ""}

    with search_snapshots.pin_current_snapshot(root) as pin:
        manifest_records = pin.manifest.get("files", [])
    manifest_paths = {}
    for rec in manifest_records:
        rel = str(rec.get("path") or "").replace("\\", "/")
        if not rel:
            continue
        if scope_prefix and rel != scope_prefix and not rel.startswith(scope_prefix + "/"):
            continue
        manifest_paths[rel] = rec

    def _in_manifest(rel: str) -> bool:
        return rel in manifest_paths

    added = []
    modified = []
    deleted = []
    for rel, rec in manifest_paths.items():
        fp = root / Path(rel)
        try:
            if not fp.exists() or not _should_scan_file(fp, root):
                deleted.append(rel)
                continue
            st = fp.stat()
            if (int(rec.get("mtime_ns") or -1) != st.st_mtime_ns
                    or int(rec.get("size") or -1) != st.st_size):
                modified.append(rel)
        except OSError:
            modified.append(rel)
    walk_target = (root / scope_prefix) if scope_prefix else root
    if scope_prefix and walk_target.is_file():
        if _should_scan_file(walk_target, root) and not _in_manifest(scope_prefix):
            added.append(scope_prefix)
    elif walk_target.is_dir():
        for walk_root, dirs, walk_files in os.walk(walk_target):
            if time.monotonic() >= deadline:
                break
            dirs[:] = [d for d in dirs if not should_skip_dir_path(Path(walk_root) / d, root)]
            for fn in walk_files:
                path = Path(walk_root) / fn
                if not path.is_file() or not _should_scan_file(path, root):
                    continue
                rel = str(path.relative_to(root)).replace("\\", "/")
                if not _in_manifest(rel):
                    added.append(rel)

    drift_files = len(added) + len(modified) + len(deleted)
    if not drift_files:
        return {"applied": False, "reason": "snapshot_clean",
                "stopped_reason": "complete",
                "drift_files": 0, "reconciled_files": 0, "removed_files": 0,
                "residue_count": 0,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "snapshot_id": ""}

    changed_paths = {}
    removed_count = 0
    reconciled_files = 0
    bytes_spent = 0
    stopped_reason = "complete"
    for rel in deleted:
        if time.monotonic() >= deadline:
            stopped_reason = "time_budget"
            break
        changed_paths[rel] = "removed"
        removed_count += 1
    if stopped_reason == "complete":
        for rel in _reconcile_order(root, modified + added, scope_prefix):
            if time.monotonic() >= deadline:
                stopped_reason = "time_budget"
                break
            fp = root / Path(rel)
            if not fp.exists() or not _should_scan_file(fp, root):
                changed_paths[rel] = "removed"
                removed_count += 1
                continue
            size = fp.stat().st_size
            if size > SEARCH_RECONCILE_MAX_BYTES:
                raise search_snapshots.SnapshotIntegrityError(
                    f"search reconcile refuses oversized file: {rel}")
            if bytes_spent + size > byte_budget:
                stopped_reason = "bytes_budget"
                break
            changed_paths[rel] = "modified"
            reconciled_files += 1
            bytes_spent += size

    processed = set(changed_paths)
    residue = [r for r in (deleted + modified + added) if r not in processed]
    if not changed_paths:
        return {"applied": False, "reason": "budget_exhausted",
                "stopped_reason": stopped_reason,
                "drift_files": drift_files, "reconciled_files": 0,
                "removed_files": 0, "residue_count": len(residue),
                "residue_sample": residue[:5],
                "duration_ms": int((time.monotonic() - started) * 1000),
                "snapshot_id": ""}

    snapshot_id = search_snapshots.publish_snapshot(
        root,
        include_file=functools.partial(_should_scan_file, project_root=root),
        # F-A11 (TOOLA 2026-11-29 round 2): the publish walk itself asks
        # should_skip_dir_path on the REAL candidate path (same predicate the
        # INDEX walks prune with); skip_dir here is only the name-only overlay.
        skip_dir=functools.partial(should_skip_dir, project_root=root),
        index=None,
        changed_paths=changed_paths,
        deadline_at=deadline,
    )
    return {"applied": True, "stopped_reason": stopped_reason,
            "drift_files": drift_files,
            "reconciled_files": reconciled_files,
            "removed_files": removed_count,
            "residue_count": len(residue),
            "residue_sample": residue[:5],
            "duration_ms": int((time.monotonic() - started) * 1000),
            "snapshot_id": snapshot_id}
