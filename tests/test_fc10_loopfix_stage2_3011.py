# -*- coding: utf-8 -*-
"""TOOLA F-C10 LOOP FIX stage 2 -- stat-reuse gate tests (qwen4 fixer).

Pins the stage 2 fast-path prior-record gate: an UNCHANGED regular file whose
FRESH os.lstat (mtime_ns, size) equals the prior record's stored stat skips the
expensive FS re-gate (resolve / is_symlink / containment), while include_file
(fresh per-publish ignore overlay + omitted-files membership) STILL runs on
every kept record. Discriminating tests:

  * a regular file swapped for a symlink whose target's (mtime_ns, size) were
    copied onto the link -- stat-equality ALONE would let it ride the reuse;
    the fresh lstat reparse-point check must refuse it (RED if the reuse path
    lets a swapped symlink through);
  * an ignore-rule CHANGE between publishes -- a record the caller now EXCLUDES
    must leave the manifest even though its stat is unchanged (RED if the
    reuse path skips the overlay/omission check);
  * a census pin: steady-state fast publish pays ZERO per-record resolves and
    exactly ONE fresh lstat per prior record (O(changed) expensive FS work);
  * a stat MISMATCH (content change with the size preserved) must fall back to
    the full gate and re-capture;
  * a prior record MISSING mtime_ns/size can never prove unchanged (full gate);
  * the capture loop keeps its fresh gate (a changed path swapped for an
    escaping symlink is dropped even while every other record rides the reuse).

Symlink creation needs SeCreateSymbolicLinkPrivilege (WinError 1314 at Medium
IL); those tests skip when unprivileged and are exercised for real by the
elevated [A] run_project_test_script runner. Junctions (mklink /J) need no
privilege and always run.
"""
import os
import subprocess
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import surgical_mapper as sm                          # noqa: E402
from orchestrator import search_snapshots as ss       # noqa: E402
from orchestrator import skip_rules as sr             # noqa: E402


def _seed(root: Path) -> dict:
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (root / "src" / "b.py").write_text("B = 2\n", encoding="utf-8")
    (root / "keep.py").write_text("K = 3\n", encoding="utf-8")
    return sm._reindex_from_disk(root)


def _include(root: Path, index: dict):
    # The production include_file lambda shape (surgical_mapper :575-578).
    omitted = index.get("snapshot_omitted_files", {})
    return lambda path: (sm._should_scan_file(path, root)
                         and sm._rel_path(str(path), str(root)) not in omitted)


def _fast_publish(root: Path, index, changed):
    # Direct fast-path publish (no self-heal fallback) so a dropped record stays
    # dropped -- this is the gate the loop fix optimizes.
    return ss.publish_snapshot(root, include_file=_include(root, index),
                               index=index, changed_paths=changed)


def _paths(root: Path) -> set:
    with ss.pin_current_snapshot(root) as pin:
        return {r["path"] for r in pin.manifest["files"]}


def _record(root: Path, rel: str) -> dict:
    with ss.pin_current_snapshot(root) as pin:
        for r in pin.manifest["files"]:
            if r["path"] == rel:
                return r
    raise AssertionError(f"record not in manifest: {rel}")


def _sync_index_entry(root: Path, index: dict, rel: str) -> None:
    import hashlib
    p = root / rel
    st = p.stat()
    index["files"][rel] = {"hash": hashlib.md5(p.read_bytes()).hexdigest(),
                           "size_bytes": st.st_size, "mtime": st.st_mtime}


def _bump_keep(root: Path, index: dict, text: str) -> None:
    (root / "keep.py").write_text(text, encoding="utf-8")
    _sync_index_entry(root, index, "keep.py")


def _symlink_or_skip(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link)
    except OSError as exc:
        raise unittest.SkipTest(f"symlink unavailable in this context: {exc}")


def _junction(target: Path, link: Path) -> bool:
    proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                          capture_output=True, text=True)
    return proc.returncode == 0


def _copy_stat(target: Path, link: Path) -> None:
    """Make the link's FOLLOWED stat equal the target's (mtime_ns, size).

    os.utime on a symlink follows the link on Windows, so this stamps the
    TARGET -- which is exactly the stat a follow-based reuse check would read
    for the link. The link's own lstat keeps the reparse-point attribute.
    """
    st = target.stat()
    os.utime(link, ns=(st.st_atime_ns, st.st_mtime_ns))


class StatReuseSymlinkSwapTests(unittest.TestCase):
    """A regular file swapped for a symlink with EQUAL (mtime_ns, size) must be
    dropped. RED if the reuse path lets a swapped symlink through."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf2_swap_")).resolve()
        self.outside = Path(tempfile.mkdtemp(prefix="lf2_outside_")).resolve()
        (self.outside / "innocent.py").write_text("I = 1\n", encoding="utf-8")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.outside, ignore_errors=True)

    def test_symlink_swap_with_equal_stat_is_dropped(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        self.assertIn("src/a.py", _paths(root))
        victim = root / "src" / "a.py"
        target = self.outside / "innocent.py"
        victim.unlink()
        _symlink_or_skip(target, victim)
        _copy_stat(target, victim)
        # The followed stat now EQUALS the target's; the prior record's stat
        # was the regular file's. Make them equal too: stamp the prior record's
        # (mtime_ns, size) onto the target so a stat-equality-only reuse would
        # keep the swapped symlink.
        prior = _record(root, "src/a.py")
        os.utime(target, ns=(prior["mtime_ns"], prior["mtime_ns"]))
        self.assertEqual(target.stat().st_mtime_ns, prior["mtime_ns"])
        self.assertEqual(target.stat().st_size, prior["size"])
        _bump_keep(root, index, "K = 33\n")
        index["files"].pop("src/a.py", None)
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths={"keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "stat-equality reuse let a swapped symlink through")
        self.assertIn("keep.py", paths)

    def test_in_root_symlink_swap_with_equal_stat_is_dropped(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        victim = root / "src" / "a.py"
        target = root / "src" / "b.py"
        prior = _record(root, "src/a.py")
        victim.unlink()
        _symlink_or_skip(target, victim)
        # Equal-size content + equal mtime: an in-root symlink (no escape) must
        # STILL be refused -- the gate rejects ALL symlinks, not just escaping.
        target.write_bytes(b"B = 22\n")
        os.utime(target, ns=(prior["mtime_ns"], prior["mtime_ns"]))
        self.assertEqual(victim.stat().st_size, prior["size"])
        self.assertEqual(victim.stat().st_mtime_ns, prior["mtime_ns"])
        _bump_keep(root, index, "K = 44\n")
        index["files"].pop("src/a.py", None)
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths={"keep.py": "modified"})
        self.assertNotIn("src/a.py", _paths(root),
                         "in-root symlink with equal stat rode the reuse")

    def test_junction_parent_swap_with_equal_stat_is_dropped(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        self.assertIn("src/a.py", _paths(root))
        import shutil
        shutil.rmtree(root / "src")
        if not _junction(self.outside, root / "src"):
            self.skipTest("junction creation unavailable")
        # The junction target carries an innocent.py; make its stat equal the
        # prior src/a.py record so stat-equality alone would keep the record.
        prior = _record(root, "src/a.py")
        target = self.outside / "innocent.py"
        os.utime(target, ns=(prior["mtime_ns"], prior["mtime_ns"]))
        _bump_keep(root, index, "K = 55\n")
        index["files"].pop("src/a.py", None)
        index["files"].pop("src/b.py", None)
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths={"keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "junction-parent swap with equal stat rode the reuse")
        self.assertIn("keep.py", paths)


class StatReuseIgnoreRuleChangeTests(unittest.TestCase):
    """A record the caller now EXCLUDES must leave the manifest on the next
    publish even when its stat is UNCHANGED (the reuse path still runs the
    overlay/omission check). RED if the reuse skips include_file."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf2_rule_")).resolve()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        sr.clear_project_ignore_cache()

    def test_ignore_rule_change_drops_unchanged_record(self):
        root = self.tmp
        (root / "assets").mkdir()
        (root / "assets" / "x.py").write_text("X = 1\n", encoding="utf-8")
        (root / "keep.py").write_text("K = 1\n", encoding="utf-8")
        index = sm._reindex_from_disk(root)
        _fast_publish(root, index, None)
        self.assertIn("assets/x.py", _paths(root))
        prior = _record(root, "assets/x.py")
        # Rule change ONLY -- assets/x.py is never touched again.
        (root / ".orchestrator_ignore").write_text("assets\n", encoding="utf-8")
        sr.clear_project_ignore_cache()
        index = sm._reindex_from_disk(root)
        self.assertNotIn("assets/x.py", index["files"])
        _bump_keep(root, index, "K = 2\n")
        _fast_publish(root, index, {"keep.py": "modified"})
        # The record's disk stat is STILL the prior one (proves the reuse
        # branch was eligible) yet the record must be gone.
        st = (root / "assets" / "x.py").stat()
        self.assertEqual(st.st_mtime_ns, prior["mtime_ns"])
        self.assertEqual(st.st_size, prior["size"])
        paths = _paths(root)
        self.assertNotIn("assets/x.py", paths,
                         "reuse skipped the overlay check: rule change not honored")
        self.assertIn("keep.py", paths)

    def test_unskip_rule_change_keeps_unchanged_record(self):
        root = self.tmp
        (root / "build").mkdir()
        (root / "build" / "gen.py").write_text("G = 1\n", encoding="utf-8")
        (root / "keep.py").write_text("K = 1\n", encoding="utf-8")
        (root / ".orchestrator_ignore").write_text("build\n", encoding="utf-8")
        sr.clear_project_ignore_cache()
        index = sm._reindex_from_disk(root)
        _fast_publish(root, index, None)
        self.assertNotIn("build/gen.py", _paths(root))
        (root / ".orchestrator_ignore").write_text("build\n!build\n", encoding="utf-8")
        sr.clear_project_ignore_cache()
        index = sm._reindex_from_disk(root)
        self.assertIn("build/gen.py", index["files"])
        _bump_keep(root, index, "K = 2\n")
        _fast_publish(root, index, {"keep.py": "modified", "build/gen.py": "modified"})
        self.assertIn("build/gen.py", _paths(root),
                      "unskip rule change not honored on the gate")

    def test_new_omission_drops_unchanged_record(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        self.assertIn("src/a.py", _paths(root))
        prior = _record(root, "src/a.py")
        # Quarantine src/a.py WITHOUT touching it (stat unchanged).
        index["snapshot_omitted_files"] = {"src/a.py": "unreadable"}
        index["files"].pop("src/a.py", None)
        _bump_keep(root, index, "K = 9\n")
        _fast_publish(root, index, {"keep.py": "modified"})
        st = (root / "src" / "a.py").stat()
        self.assertEqual(st.st_mtime_ns, prior["mtime_ns"])
        self.assertEqual(st.st_size, prior["size"])
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "reuse skipped the membership check: omission not honored")
        self.assertIn("keep.py", paths)


class StatReuseCensusTests(unittest.TestCase):
    """Steady-state fast publish: ZERO per-record resolves, ONE fresh lstat per
    prior record, O(changed) expensive FS work. RED if the reuse re-resolves."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf2_census_")).resolve()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_unchanged_records_pay_no_resolve_and_one_findfirst_per_component(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        n_prior = len(_paths(root))
        _bump_keep(root, index, "K = 7\n")
        real_resolve = Path.resolve
        real_ffx = sm._LFC10_FFX
        counts = {"resolve": 0, "ffx": 0}
        record_resolves = {"membership": 0}
        root_str = str(root)

        def counting_resolve(self, *a, **k):
            counts["resolve"] += 1
            s = str(self)
            # Count ONLY resolves of actual source-record paths under root, not
            # the snapshot store / staging / lease paths (also under root).
            if (s != root_str and s.startswith(root_str)
                    and ".orchestrator_cache" not in s):
                record_resolves["membership"] += 1
            return real_resolve(self, *a, **k)

        def counting_ffx(path, *a, **k):
            counts["ffx"] += 1
            return real_ffx(path, *a, **k)

        with mock.patch.object(Path, "resolve", counting_resolve), \
                mock.patch.object(sm, "_LFC10_FFX", counting_ffx):
            _fast_publish(root, index, {"keep.py": "modified"})
        # Round 2: the gate-time verifier pays ZERO resolves for unchanged
        # records (FindFirstFileExW per component instead). The only source-path
        # resolves left are O(changed): the ONE changed path's full-gate guard +
        # membership + capture_stable_file. RED if unchanged records re-resolve.
        self.assertLessEqual(record_resolves["membership"], 4,
                             f"reuse re-resolved unchanged records: {record_resolves}")
        # Fresh find-first evidence: at least ONE call per prior record (the
        # leaf is ALWAYS re-checked), plus ONE per DISTINCT parent dir (the
        # per-pass proof memo). Upper bound: leaf per record + every component
        # of every record (no memo reuse) + the changed path's calls.
        self.assertGreaterEqual(counts["ffx"], n_prior,
                                f"verifier did not find-first every prior record: {counts}")
        self.assertLessEqual(counts["ffx"], n_prior * 4 + 8,
                             f"unexpected extra find-first work: {counts}")

    def test_stat_mismatch_undeclared_change_raises_hash_mismatch(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        # Change src/a.py content with the SAME size, do NOT declare it in
        # changed_paths, but DO update the authoritative INDEX. The prior
        # record's stat no longer matches, so the reuse cannot prove unchanged
        # and the full gate keeps the verbatim (stale) record; the validator
        # then sees INDEX hash != record hash and raises. This pins that a
        # stat mismatch never lets a stale record masquerade as fresh content.
        (root / "src" / "a.py").write_text("A = 9\n", encoding="utf-8")
        _sync_index_entry(root, index, "src/a.py")
        _bump_keep(root, index, "K = 8\n")
        with self.assertRaises(ss.SnapshotIntegrityError):
            _fast_publish(root, index, {"keep.py": "modified"})

    def test_declared_stat_mismatch_recaptures_new_bytes(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        # A DECLARED change is re-captured by the capture loop (fresh gate),
        # independent of the prior-record reuse: new bytes land in the manifest.
        (root / "src" / "a.py").write_text("A = 9\n", encoding="utf-8")
        _sync_index_entry(root, index, "src/a.py")
        _bump_keep(root, index, "K = 8\n")
        _fast_publish(root, index, {"keep.py": "modified", "src/a.py": "modified"})
        with ss.pin_current_snapshot(root) as pin:
            self.assertEqual(pin.read_bytes("src/a.py"), b"A = 9\r\n")


class StatReuseCaptureLoopTests(unittest.TestCase):
    """The capture loop keeps its FRESH gate and never consults the reuse."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf2_cap_")).resolve()
        self.outside = Path(tempfile.mkdtemp(prefix="lf2_capout_")).resolve()
        (self.outside / "innocent.py").write_text("I = 1\n", encoding="utf-8")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.outside, ignore_errors=True)

    def test_changed_path_swapped_for_escaping_symlink_is_dropped(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        victim = root / "src" / "a.py"
        victim.unlink()
        _symlink_or_skip(self.outside / "innocent.py", victim)
        # Declare the swapped file as CHANGED: the capture loop's fresh gate
        # must refuse it even though every other record rides the reuse.
        _bump_keep(root, index, "K = 11\n")
        index["files"].pop("src/a.py", None)
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None,
                            changed_paths={"keep.py": "modified",
                                           "src/a.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "capture loop consulted the reuse / skipped its fresh gate")
        self.assertIn("keep.py", paths)

    def test_escape_gate_still_drops_escaping_symlink_record(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        victim = root / "src" / "a.py"
        victim.unlink()
        _symlink_or_skip(self.outside / "innocent.py", victim)
        _bump_keep(root, index, "K = 12\n")
        index["files"].pop("src/a.py", None)
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths={"keep.py": "modified"})
        self.assertNotIn("src/a.py", _paths(root),
                         "escape gate removed: symlink record rode the reuse")


class GateTimeVerificationTests(unittest.TestCase):
    """Stage 2 round 2 (blind audit S2B-01/02/03): the reuse decision must be
    self-sufficient AT GATE TIME. A parent-chain safety proof or a canonical
    spelling taken at publish start is stale by the gate; each test below
    changes the disk AFTER the prior publish (and, for the TOCTOU case, AFTER
    the publish-start seam) and requires the record to leave the manifest.
    Mirrors the auditor's RegressionDiscriminators assertions."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf2r2_gate_")).resolve()
        self.outside = Path(tempfile.mkdtemp(prefix="lf2r2_gateout_")).resolve()
        (self.outside / "a.py").write_bytes(b"E = 9\r\n")
        (self.outside / "b.py").write_bytes(b"E = 8\r\n")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.outside, ignore_errors=True)

    def _prior_records(self, root):
        with ss.pin_current_snapshot(root) as pin:
            return {r["path"]: r for r in pin.manifest["files"]}

    def _stamp_outside_equal(self, root, prior):
        for name in ("a.py", "b.py"):
            rec = prior["src/" + name]
            os.utime(self.outside / name, ns=(rec["mtime_ns"], rec["mtime_ns"]))
            self.assertEqual((self.outside / name).stat().st_size, rec["size"])

    def test_equal_stat_parent_junction_requires_independent_containment(self):
        # S2B-01: parent src swapped for an ESCAPING junction; the outside
        # leaves carry the prior records' exact (mtime_ns, size). With a
        # PERMISSIVE callback only containment can drop them.
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        prior = self._prior_records(root)
        self._stamp_outside_equal(root, prior)
        (root / "src").rename(root / "saved_src")
        if not _junction(self.outside, root / "src"):
            self.skipTest("junction creation unavailable")
        _bump_keep(root, index, "K = 21\n")
        ss.publish_snapshot(root, include_file=lambda p: True,
                            index=None, changed_paths={"keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "S2B-01: escaping parent junction rode the stat-equal reuse")
        self.assertNotIn("src/b.py", paths)
        self.assertIn("keep.py", paths)

    def test_parent_swap_after_proof_before_gate_production_callback(self):
        # S2B-02: TOCTOU -- the parent swap happens AFTER the publish-start
        # seam (seed) but BEFORE the gate, with the PRODUCTION callback.
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        prior = self._prior_records(root)
        self._stamp_outside_equal(root, prior)
        _bump_keep(root, index, "K = 22\n")
        real_seed = sm.seed_publish_canon_for_proven

        def swap_after_seed(*a, **k):
            result = real_seed(*a, **k)
            (root / "src").rename(root / "saved_src")
            if not _junction(self.outside, root / "src"):
                raise unittest.SkipTest("junction creation unavailable")
            return result

        with mock.patch.object(sm, "seed_publish_canon_for_proven", swap_after_seed):
            ss.publish_snapshot(root, include_file=_include(root, index),
                                index=None, changed_paths={"keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "S2B-02: post-proof parent swap rode the stale-proof reuse")
        self.assertIn("keep.py", paths)

    def test_case_only_rename_obeys_fresh_canonical_omission(self):
        # S2B-03: case-only rename keeps (mtime_ns, size); the omission uses
        # the NEW canonical spelling. The stale manifest spelling must not
        # keep the record (search shape) -- the fresh canonical key decides.
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        prior = self._prior_records(root)
        (root / "src" / "a.py").rename(root / "src" / "A.PY")
        self.assertEqual((root / "src" / "A.PY").stat().st_mtime_ns,
                         prior["src/a.py"]["mtime_ns"])
        index["snapshot_omitted_files"] = {"src/A.PY": "quarantined"}
        _bump_keep(root, index, "K = 23\n")
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths={"keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "S2B-03: stale manifest spelling kept the renamed record")
        self.assertNotIn("src/A.PY", paths)
        self.assertIn("keep.py", paths)


    def test_case_only_parent_rename_obeys_fresh_canonical_omission(self):
        # S2B-03 extension: a case-only PARENT rename (src -> SRC) also keeps
        # the leaf stat; the fresh canonical omission uses SRC/a.py. The
        # gate-time parent proof must refuse the stale src spelling.
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        (root / "src").rename(root / "SRC")
        index["snapshot_omitted_files"] = {"SRC/a.py": "quarantined"}
        _bump_keep(root, index, "K = 24\n")
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths={"keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "case-only parent rename kept the stale-spelling record")
        self.assertNotIn("SRC/a.py", paths)
        self.assertIn("keep.py", paths)
        self.assertIn("src/b.py", paths)


    def test_parent_swap_between_publishes_is_caught_by_fresh_proof(self):
        # The per-pass parent-proof memo must NOT span publishes: publish 1
        # proves src; between publishes src becomes an escaping junction with
        # stat-equal leaves; publish 2 must re-prove and drop both records.
        # RED if the memo persists across publishes (reset removed AND the
        # pin-clear no longer drops it).
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        prior = self._prior_records(root)
        self._stamp_outside_equal(root, prior)
        _bump_keep(root, index, "K = 25\n")
        _fast_publish(root, index, {"keep.py": "modified"})
        self.assertIn("src/a.py", _paths(root))
        (root / "src").rename(root / "saved_src")
        if not _junction(self.outside, root / "src"):
            self.skipTest("junction creation unavailable")
        _bump_keep(root, index, "K = 26\n")
        ss.publish_snapshot(root, include_file=lambda p: True,
                            index=None, changed_paths={"keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "parent-proof memo spanned publishes: swapped parent kept")
        self.assertNotIn("src/b.py", paths)
        self.assertIn("keep.py", paths)

    def test_same_pass_sibling_parent_swap_after_first_callback(self):
        # S2R2C-01: the callback for src/a.py swaps src for an ESCAPING junction
        # AFTER a.py was verified, within the SAME gate pass. The outside leaves
        # carry the prior records' exact (mtime_ns, size). The later sibling
        # src/b.py must NOT ride a cached-True parent proof: its own gate-time
        # verification must re-prove the (now reparse) parent and drop it.
        # RED on the round-2 per-pass memo; GREEN with per-record parent FFX.
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        prior = self._prior_records(root)
        self._stamp_outside_equal(root, prior)
        state = {"swapped": False}

        def swapping_include(p):
            if p == root / "src" / "a.py" and not state["swapped"]:
                (root / "src").rename(root / "saved_src")
                if not _junction(self.outside, root / "src"):
                    raise unittest.SkipTest("junction creation unavailable")
                state["swapped"] = True
            return True

        _bump_keep(root, index, "K = 27\n")
        ss.publish_snapshot(root, include_file=swapping_include,
                            index=None, changed_paths={"keep.py": "modified"})
        self.assertTrue(state["swapped"])
        paths = _paths(root)
        self.assertNotIn("src/b.py", paths,
                         "S2R2C-01: stale same-pass parent proof kept escaped sibling")
        self.assertIn("keep.py", paths)

    def test_verifier_helper_oserror_fails_closed(self):
        # An OS error from the FFX helper must answer False (full-gate fallback),
        # never propagate out of verify_reuse_record.
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        prior = self._prior_records(root)
        rec = prior["src/a.py"]

        def raising_ffx(*a, **k):
            raise OSError("synthetic FFX failure")

        with mock.patch.object(sm, "_LFC10_FFX", raising_ffx):
            got = sm.verify_reuse_record(str(root), "src/a.py",
                                         rec["mtime_ns"], rec["size"])
        self.assertIs(got, False)
        # And the publish still succeeds via the full gate (record kept, bytes ok).
        _bump_keep(root, index, "K = 28\n")
        with mock.patch.object(sm, "_LFC10_FFX", raising_ffx):
            _fast_publish(root, index, {"keep.py": "modified"})
        self.assertIn("src/a.py", _paths(root))


    def test_same_pass_parent_case_rename_drops_stale_spelling(self):
        # S2R3B-01: the callback for src/a.py renames src -> SRC (case-only)
        # within the SAME gate pass and adds a FRESH canonical omission for
        # SRC/b.py. The leaf stat and the GFA reparse attr (16) are unchanged,
        # so the per-record GFA recheck cannot see the rename mid-pass. The
        # end-of-pass parent-case re-proof must catch it and re-gate the reused
        # records under src: src/b.py obeys the FRESH omission (SRC/b.py) and is
        # dropped, exactly like the Stage 1 control. src/a.py has no omission and
        # Stage 1 keeps it under its manifest spelling, so it stays. RED on the
        # round-3 per-pass memo (b.py survived); GREEN with the sweep.
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        state = {"renamed": False}

        def renaming_include(p):
            if p == root / "src" / "a.py" and not state["renamed"]:
                (root / "src").rename(root / "SRC")
                index["snapshot_omitted_files"] = {"SRC/b.py": "quarantined"}
                state["renamed"] = True
            return _include(root, index)(p)

        _bump_keep(root, index, "K = 29\n")
        ss.publish_snapshot(root, include_file=renaming_include,
                            index=None, changed_paths={"keep.py": "modified"})
        self.assertTrue(state["renamed"])
        paths = _paths(root)
        self.assertNotIn("src/b.py", paths,
                         "S2R3B-01: stale same-pass parent case proof kept omitted sibling")
        self.assertNotIn("SRC/b.py", paths)
        self.assertIn("keep.py", paths)

    def test_end_of_pass_sweep_is_zero_cost_when_no_parent_changed(self):
        # The sweep returns an EMPTY set in the steady state (no callback
        # renamed a parent), so the re-gate loop never runs and unchanged
        # records pay zero extra resolves. RED if the sweep re-gates records
        # whose parents did not change.
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        _bump_keep(root, index, "K = 30\n")
        real_resolve = Path.resolve
        root_str = str(root)
        counts = {"membership": 0}

        def counting_resolve(self, *a, **k):
            s = str(self)
            if (s != root_str and s.startswith(root_str)
                    and ".orchestrator_cache" not in s):
                counts["membership"] += 1
            return real_resolve(self, *a, **k)

        with mock.patch.object(Path, "resolve", counting_resolve):
            changed = sm.reprove_reuse_parent_cases()
            _fast_publish(root, index, {"keep.py": "modified"})
        self.assertEqual(changed, set(),
                         "steady-state sweep reported a changed parent")
        self.assertLessEqual(counts["membership"], 4,
                             f"sweep re-gated unchanged records: {counts}")
        self.assertIn("src/a.py", _paths(root))
        self.assertIn("src/b.py", _paths(root))


    def test_injected_toctou_after_gfa_is_closed_by_end_of_pass_sweep(self):
        # S2R3B-02: deterministic fault injection swaps src for an ESCAPING
        # junction immediately AFTER the per-record GFA reparse check of src
        # returns attr=16 (a real directory), BEFORE the leaf FFX. The reuse
        # branch keeps src/a.py at decision time (the GFA evidence was fresh
        # when taken). The end-of-pass sweep re-proves src via FFX, sees the
        # reparse attribute NOW, and re-gates src/a.py with the full stage 1
        # containment gate -> dropped, matching the Stage 1 control. This is
        # fault injection, not a naturally timed exploit; the sweep closes the
        # GFA->leaf-decision window for any parent that became reparse mid-pass.
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        prior = self._prior_records(root)
        self._stamp_outside_equal(root, prior)
        state = {"swapped": False, "attr": None}
        real_gfa = sm._LFC10_GFA

        def injecting_gfa(p):
            attr = real_gfa(p)
            if str(p) == str(root / "src") and not state["swapped"]:
                (root / "src").rename(root / "saved_src")
                if not _junction(self.outside, root / "src"):
                    raise unittest.SkipTest("junction creation unavailable")
                state["swapped"] = True
                state["attr"] = int(attr)
            return attr

        _bump_keep(root, index, "K = 31\n")
        with mock.patch.object(sm, "_LFC10_GFA", injecting_gfa):
            ss.publish_snapshot(root, include_file=lambda p: True,
                                index=None, changed_paths={"keep.py": "modified"})
        self.assertTrue(state["swapped"])
        self.assertEqual(state["attr"], 16)
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "S2R3B-02: injected post-GFA junction swap rode the reuse")
        self.assertNotIn("src/b.py", paths)
        self.assertIn("keep.py", paths)


    def test_concurrent_verify_does_not_contaminate_leaf_buffer(self):
        # S2R4B-01: the WIN32_FIND_DATA output buffer must be PER-CALL. A second
        # thread verifying a SAFE same-leaf record between this thread's leaf
        # FindClose and its attribute read must NOT overwrite the victim's
        # symlink attributes (1056) with the safe record's regular attributes
        # (32). Deterministic scheduling injection via a FindClose hook; RED on
        # the round-4 module-global buffer, GREEN with per-call buffers.
        import concurrent.futures
        import threading
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        prior = self._prior_records(root)
        rec = prior["src/a.py"]
        self._stamp_outside_equal(root, prior)
        # safe project: a regular src/a.py with the SAME (mtime_ns, size)
        safe = Path(tempfile.mkdtemp(prefix="lf2r5_safe_")).resolve()
        try:
            (safe / "src").mkdir()
            (safe / "src" / "a.py").write_bytes(b"A = 1\r\n")
            os.utime(safe / "src" / "a.py", ns=(rec["mtime_ns"], rec["mtime_ns"]))
            self.assertEqual((safe / "src" / "a.py").stat().st_size, rec["size"])
            # victim: src/a.py swapped for an escaping symlink, stat-equal target
            (root / "src" / "a.py").rename(root / "saved_a.txt")
            _symlink_or_skip(self.outside / "a.py", root / "src" / "a.py")
            state = {"injected": False, "other_result": None}
            real_ffx, real_fc = sm._LFC10_FFX, sm._LFC10_FC
            local = threading.local()
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)

            def tracking_ffx(p, *a):
                local.path = str(p)
                return real_ffx(p, *a)

            def injecting_close(handle):
                result = real_fc(handle)
                if (getattr(local, "path", None) == str(root / "src" / "a.py")
                        and not state["injected"]):
                    state["injected"] = True
                    state["other_result"] = pool.submit(
                        sm.verify_reuse_record, str(safe), "src/a.py",
                        rec["mtime_ns"], rec["size"]).result(timeout=10)
                return result

            _bump_keep(root, index, "K = 32\n")
            with mock.patch.object(sm, "_LFC10_FFX", tracking_ffx), \
                    mock.patch.object(sm, "_LFC10_FC", injecting_close):
                ss.publish_snapshot(root, include_file=lambda p: True,
                                    index=None, changed_paths={"keep.py": "modified"})
            pool.shutdown(wait=True)
            self.assertTrue(state["injected"])
            self.assertIs(state["other_result"], True)
            paths = _paths(root)
            self.assertNotIn("src/a.py", paths,
                             "S2R4B-01: cross-thread buffer contamination kept escaped symlink")
            self.assertIn("keep.py", paths)
        finally:
            import shutil
            shutil.rmtree(safe, ignore_errors=True)

    def test_two_real_concurrent_publishes_do_not_contaminate(self):
        # S2R4B-01 acceptance (b): TWO REAL publishes on two threads / two
        # projects, interleaved by a FindClose hook (no synthetic verify call).
        # The victim project's escaped src/a.py symlink must be dropped even
        # though the other thread runs a full real publish_snapshot mid-leaf.
        import concurrent.futures
        import threading
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        prior = self._prior_records(root)
        rec = prior["src/a.py"]
        self._stamp_outside_equal(root, prior)
        safe = Path(tempfile.mkdtemp(prefix="lf2r5_safe2_")).resolve()
        try:
            (safe / "a.py").write_bytes(b"A = 1\r\n")
            os.utime(safe / "a.py", ns=(rec["mtime_ns"], rec["mtime_ns"]))
            self.assertEqual((safe / "a.py").stat().st_size, rec["size"])
            sm._reindex_from_disk(safe)
            (root / "src" / "a.py").rename(root / "saved_a.txt")
            _symlink_or_skip(self.outside / "a.py", root / "src" / "a.py")
            state = {"interleaved": False}
            real_ffx, real_fc = sm._LFC10_FFX, sm._LFC10_FC
            local = threading.local()
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)

            def tracking_ffx(p, *a):
                local.path = str(p)
                return real_ffx(p, *a)

            def injecting_close(handle):
                result = real_fc(handle)
                if (getattr(local, "path", None) == str(root / "src" / "a.py")
                        and not state["interleaved"]):
                    state["interleaved"] = True
                    pool.submit(ss.publish_snapshot, safe,
                                include_file=lambda p: True, index=None,
                                changed_paths={}).result(timeout=15)
                return result

            _bump_keep(root, index, "K = 33\n")
            with mock.patch.object(sm, "_LFC10_FFX", tracking_ffx), \
                    mock.patch.object(sm, "_LFC10_FC", injecting_close):
                ss.publish_snapshot(root, include_file=lambda p: True,
                                    index=None, changed_paths={"keep.py": "modified"})
            pool.shutdown(wait=True)
            self.assertTrue(state["interleaved"])
            paths = _paths(root)
            self.assertNotIn("src/a.py", paths,
                             "S2R4B-01: two-real-publish cross-thread contamination")
            self.assertIn("keep.py", paths)
        finally:
            import shutil
            shutil.rmtree(safe, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()