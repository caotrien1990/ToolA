# -*- coding: utf-8 -*-
"""TOOLA F-C10 LOOP FIX stage 1 -- pinning + discriminating tests (qwen4 fixer).

Pins the fast-path prior-record gate semantics that the loop fix must preserve:
  * the containment / symlink-escape guard at search_snapshots publish_snapshot
    (is_symlink + resolve + is_relative_to) -- RED if the predicate is removed;
  * the omitted-files membership check (a quarantined record must leave the
    manifest on the next fast publish) -- RED if the membership check is dropped;
  * the project-ignore overlay reaching the fast gate, including a rule CHANGE
    between two publishes -- RED if the overlay is dropped or cached stale;
  * symlink/junction substitution mid-stream (a prior record replaced by a link
    that escapes root must be dropped on the next publish);
  * _rel_path key identity vs the old double-resolve form, incl. the fallback.

The escape/membership/substitution tests drive publish_snapshot DIRECTLY with
the production include_file lambda shape (should_scan + _rel_path membership),
so the fast prior-record gate is exercised without the _publish_search_snapshot
self-heal fallback re-adding a dropped record via a full walk.

Symlink creation needs SeCreateSymbolicLinkPrivilege (WinError 1314 at Medium
IL); those tests skip when unprivileged and are exercised for real by the
elevated [A] run_project_test_script runner. Junctions (mklink /J) need no
privilege and always run.
"""
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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


def _sync_index_entry(root: Path, index: dict, rel: str) -> None:
    p = root / rel
    st = p.stat()
    index["files"][rel] = {"hash": hashlib.md5(p.read_bytes()).hexdigest(),
                           "size_bytes": st.st_size, "mtime": st.st_mtime}


def _symlink_or_skip(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link)
    except OSError as exc:
        raise unittest.SkipTest(f"symlink unavailable in this context: {exc}")


def _junction(target: Path, link: Path) -> bool:
    proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                          capture_output=True, text=True)
    return proc.returncode == 0


class EscapeGatePinningTests(unittest.TestCase):
    """The guard is the ONLY containment boundary on the fast path. Each test
    drives the production fast gate and goes RED if the predicate is removed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf1_escape_")).resolve()
        self.outside = Path(tempfile.mkdtemp(prefix="lf1_outside_")).resolve()
        (self.outside / "secret.py").write_text("S = 1\n", encoding="utf-8")
        (self.outside / "innocent.py").write_text("I = 1\n", encoding="utf-8")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.outside, ignore_errors=True)

    def test_symlink_record_escaping_root_is_dropped_on_fast_publish(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        self.assertIn("src/a.py", _paths(root))
        victim = root / "src" / "a.py"
        victim.unlink()
        # An INNOCENT outside filename: the secret/junk glob must NOT be what
        # drops this record -- only the containment guard may decide it.
        _symlink_or_skip(self.outside / "innocent.py", victim)
        (root / "src" / "b.py").write_text("B = 22\n", encoding="utf-8")
        _sync_index_entry(root, index, "src/b.py")
        index["files"].pop("src/a.py", None)
        # Search shape (index=None): the gate decision is observed directly,
        # without the authoritative-INDEX validator masking a kept escape record.
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths={"src/b.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "escape-gate removed: symlink record rode the reuse")
        self.assertIn("src/b.py", paths)

    def test_junction_record_escaping_root_is_dropped_on_fast_publish(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        victim_dir = root / "src"
        import shutil
        shutil.rmtree(victim_dir)
        if not _junction(self.outside, victim_dir):
            self.skipTest("junction creation unavailable")
        (root / "keep.py").write_text("K = 33\n", encoding="utf-8")
        _sync_index_entry(root, index, "keep.py")
        index["files"].pop("src/a.py", None)
        index["files"].pop("src/b.py", None)
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths={"keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "escape-gate removed: junction-escaped record kept")
        self.assertNotIn("src/secret.py", paths)
        self.assertIn("keep.py", paths)


class OmittedMembershipTests(unittest.TestCase):
    """The omitted-files membership check must drop a quarantined record on the
    next fast publish. RED if the membership check is removed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf1_omit_")).resolve()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_omitted_record_leaves_manifest_on_fast_publish(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        self.assertIn("src/a.py", _paths(root))
        # Quarantine src/a.py (still on disk) in the authoritative INDEX.
        index["snapshot_omitted_files"] = {"src/a.py": "unreadable"}
        index["files"].pop("src/a.py", None)
        (root / "src" / "b.py").write_text("B = 9\n", encoding="utf-8")
        _sync_index_entry(root, index, "src/b.py")
        _fast_publish(root, index, {"src/b.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "membership check dropped: omitted record rode the reuse")
        self.assertIn("src/b.py", paths)


class IgnoreOverlayTests(unittest.TestCase):
    """The project-ignore overlay must reach the fast gate, and a rule CHANGE
    between two publishes must take effect (no stale per-publish cache)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf1_overlay_")).resolve()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        sr.clear_project_ignore_cache()

    def test_overlay_excludes_dir_on_fast_publish(self):
        root = self.tmp
        (root / "build").mkdir()
        (root / "build" / "gen.py").write_text("G = 1\n", encoding="utf-8")
        (root / "keep.py").write_text("K = 1\n", encoding="utf-8")
        (root / ".orchestrator_ignore").write_text("build\n", encoding="utf-8")
        sr.clear_project_ignore_cache()
        index = sm._reindex_from_disk(root)
        self.assertNotIn("build/gen.py", index["files"])
        _fast_publish(root, index, None)
        self.assertNotIn("build/gen.py", _paths(root))
        self.assertIn("keep.py", _paths(root))

    def test_overlay_rule_change_between_publishes_takes_effect(self):
        root = self.tmp
        (root / "assets").mkdir()
        (root / "assets" / "x.py").write_text("X = 1\n", encoding="utf-8")
        (root / "keep.py").write_text("K = 1\n", encoding="utf-8")
        index = sm._reindex_from_disk(root)
        _fast_publish(root, index, None)
        self.assertIn("assets/x.py", _paths(root))
        (root / ".orchestrator_ignore").write_text("assets\n", encoding="utf-8")
        sr.clear_project_ignore_cache()
        index = sm._reindex_from_disk(root)
        self.assertNotIn("assets/x.py", index["files"])
        (root / "keep.py").write_text("K = 2\n", encoding="utf-8")
        _sync_index_entry(root, index, "keep.py")
        _fast_publish(root, index, {"keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("assets/x.py", paths,
                         "overlay dropped/stale: rule change not honored on fast gate")
        self.assertIn("keep.py", paths)

    def test_overlay_unskip_change_between_publishes_takes_effect(self):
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
        (root / "keep.py").write_text("K = 2\n", encoding="utf-8")
        _sync_index_entry(root, index, "keep.py")
        _fast_publish(root, index, {"keep.py": "modified", "build/gen.py": "modified"})
        self.assertIn("build/gen.py", _paths(root),
                      "overlay unskip change not honored on fast gate")


class SymlinkSubstitutionMidStreamTests(unittest.TestCase):
    """A prior record replaced by an in-root symlink mid-stream must be dropped
    (the gate refuses ALL symlinks, not just escaping ones)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf1_subst_")).resolve()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_in_root_symlink_substitution_is_dropped(self):
        root = self.tmp
        index = _seed(root)
        _fast_publish(root, index, None)
        self.assertIn("src/a.py", _paths(root))
        victim = root / "src" / "a.py"
        victim.unlink()
        _symlink_or_skip(root / "src" / "b.py", victim)
        (root / "keep.py").write_text("K = 5\n", encoding="utf-8")
        _sync_index_entry(root, index, "keep.py")
        index["files"].pop("src/a.py", None)
        _fast_publish(root, index, {"keep.py": "modified"})
        self.assertNotIn("src/a.py", _paths(root),
                         "symlink gate weakened: in-root symlink record kept")


class RelPathKeyIdentityTests(unittest.TestCase):
    """_rel_path must return the SAME key as the old double-resolve form for
    canonical absolute inputs, and fall back correctly for other spellings."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf1_relpath_")).resolve()
        (self.tmp / "sub").mkdir()
        (self.tmp / "sub" / "f.py").write_text("F = 1\n", encoding="utf-8")
        sm.clear_rel_path_root_cache()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        sm.clear_rel_path_root_cache()

    def test_canonical_absolute_matches_old_form(self):
        root = self.tmp
        p = root / "sub" / "f.py"
        old = str(p.resolve().relative_to(root.resolve())).replace("\\", "/")
        self.assertEqual(sm._rel_path(str(p), str(root)), old)
        self.assertEqual(sm._rel_path(p, root), old)

    def test_case_variant_spelling_returns_canonical_key(self):
        # Audit F3: compare EXACTLY (case-sensitive) -- the omission dict
        # lookup is case-sensitive, a casefold comparison hid the F1 defect.
        root = self.tmp
        p = root / "sub" / "f.py"
        variant = str(p).upper()
        old = str(p.resolve().relative_to(root.resolve())).replace("\\", "/")
        got = sm._rel_path(variant, str(root))
        self.assertEqual(got, old)

    def test_relative_input_falls_back_to_resolve(self):
        root = self.tmp
        cwd = os.getcwd()
        try:
            os.chdir(root)
            old = str((root / "sub" / "f.py").resolve().relative_to(root.resolve())).replace("\\", "/")
            self.assertEqual(sm._rel_path("sub/f.py", str(root)), old)
        finally:
            os.chdir(cwd)

    def test_root_cache_is_bounded_and_clearable(self):
        sm.clear_rel_path_root_cache()
        f = str(self.tmp / "sub" / "f.py")
        for i in range(sm._REL_PATH_ROOT_CACHE_MAX + 10):
            # Each root is a real distinct dir so resolve succeeds; the file is
            # outside it, exercising the fallback, but the root still gets cached.
            r = self.tmp / f"r{i}"
            r.mkdir()
            try:
                sm._rel_path(f, str(r))
            except ValueError:
                pass  # file outside root: fallback raises, root still cached
        self.assertLessEqual(len(sm._REL_PATH_ROOT_CACHE), sm._REL_PATH_ROOT_CACHE_MAX)
        sm.clear_rel_path_root_cache()
        self.assertEqual(len(sm._REL_PATH_ROOT_CACHE), 0)


class OverlayPrecedenceEquivalenceTests(unittest.TestCase):
    """_ignored_name_with_overlay must apply the SAME precedence as
    skip_rules.ignored_directory_name for any overlay pair."""

    def test_precedence_matches_shared_gate(self):
        parts = ("C:\\", "proj", "Build", "sub", "f.py")
        cases = [
            (frozenset(), frozenset()),
            (frozenset({"build"}), frozenset()),
            (frozenset({"build"}), frozenset({"build"})),
            (frozenset({"sub"}), frozenset({"build"})),
            (frozenset({"_backup_*t*z"}), frozenset()),
        ]
        for skips, unskips in cases:
            ref = None
            for name in [str(p).lower() for p in parts]:
                if name in sr.DOT_DIRS_SEARCHABLE:
                    continue
                if sr.name_matches_ignore(name, unskips):
                    continue
                if sr.name_matches_ignore(name, skips):
                    ref = name; break
                if name in sr.SKIP_DIRS or sr.name_matches_ignore(name, sr.SKIP_DIR_GLOBS):
                    ref = name; break
            self.assertEqual(sm._ignored_name_with_overlay(parts, skips, unskips), ref,
                             f"precedence drift for skips={sorted(skips)} unskips={sorted(unskips)}")


class IndependentEscapeGateTests(unittest.TestCase):
    """Audit F3: pin the containment guard with a PERMISSIVE include_file
    (lambda path: True) so no second containment refusal (the production
    callback's _rel_path(...).relative_to(...)) can mask a removed predicate.
    RED when ONLY is_relative_to is removed; RED when both are removed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf1r2_indep_")).resolve()
        self.outside = Path(tempfile.mkdtemp(prefix="lf1r2_out_")).resolve()
        (self.outside / "innocent.py").write_text("I = 1\n", encoding="utf-8")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.outside, ignore_errors=True)

    def test_symlink_escape_dropped_with_permissive_callback(self):
        root = self.tmp
        _seed(root)
        ss.publish_snapshot(root, include_file=lambda path: True,
                            index=None, changed_paths=None)
        self.assertIn("src/a.py", _paths(root))
        victim = root / "src" / "a.py"
        victim.unlink()
        _symlink_or_skip(self.outside / "innocent.py", victim)
        (root / "keep.py").write_text("K = 44\n", encoding="utf-8")
        ss.publish_snapshot(root, include_file=lambda path: True,
                            index=None, changed_paths={"keep.py": "modified"})
        self.assertNotIn("src/a.py", _paths(root),
                         "escape guard removed: permissive callback kept the escape")

    def test_junction_escape_dropped_with_permissive_callback(self):
        root = self.tmp
        _seed(root)
        ss.publish_snapshot(root, include_file=lambda path: True,
                            index=None, changed_paths=None)
        victim_dir = root / "src"
        import shutil
        shutil.rmtree(victim_dir)
        if not _junction(self.outside, victim_dir):
            self.skipTest("junction creation unavailable")
        (root / "keep.py").write_text("K = 45\n", encoding="utf-8")
        ss.publish_snapshot(root, include_file=lambda path: True,
                            index=None, changed_paths={"keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/a.py", paths,
                         "is_relative_to removed: junction escape rode the reuse")
        self.assertNotIn("src/innocent.py", paths)


class CanonicalKeyIdentityTests(unittest.TestCase):
    """Audit F1: _rel_path must return EXACTLY HEAD's canonical key
    (case-sensitive equality -- the omission dict lookup is case-sensitive)
    for case-variant, '..', junction-alias and relative spellings, both
    unpinned and inside a pinned publish."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf1r2_canon_")).resolve()
        (self.tmp / "src").mkdir()
        (self.tmp / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
        (self.tmp / "build").mkdir()
        (self.tmp / "build" / "a.py").write_text("A = 2\n", encoding="utf-8")
        if not _junction(self.tmp / "build", self.tmp / "alias"):
            self.skipTest("junction creation unavailable")
        sm.clear_rel_path_root_cache()

    def tearDown(self):
        import shutil
        # unlink the junction before rmtree so the target tree is not walked
        try:
            (self.tmp / "alias").rmdir()
        except OSError:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)
        sm.clear_rel_path_root_cache()

    def _head_key(self, spelling):
        p = Path(spelling)
        return str(p.resolve().relative_to(self.tmp.resolve())).replace("\\", "/")

    def _spellings(self):
        root = self.tmp
        return {
            "canonical": str(root / "src" / "a.py"),
            "case_variant": str(root / "SRC" / "A.PY"),
            "dotdot": str(root / "src" / ".." / "src" / "a.py"),
            "junction_alias": str(root / "alias" / "a.py"),
            "mixed_sep": str(root / "src" / "a.py").replace("\\", "/"),
        }

    def test_unpinned_keys_equal_head_exactly(self):
        cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            for name, sp in self._spellings().items():
                self.assertEqual(sm._rel_path(sp, str(self.tmp)), self._head_key(sp),
                                 f"unpinned key drift for {name}")
            self.assertEqual(sm._rel_path("src/a.py", str(self.tmp)), "src/a.py")
        finally:
            os.chdir(cwd)

    def test_pinned_keys_equal_head_exactly(self):
        root = self.tmp
        sm.pin_publish_ignore_overlay(root, sr.load_project_ignore(root))
        try:
            cwd = os.getcwd()
            os.chdir(root)
            try:
                for name, sp in self._spellings().items():
                    self.assertEqual(sm._rel_path(sp, str(root)), self._head_key(sp),
                                     f"pinned key drift for {name}")
                # second pass exercises the canon memo -- still exact
                for name, sp in self._spellings().items():
                    self.assertEqual(sm._rel_path(sp, str(root)), self._head_key(sp),
                                     f"pinned memo key drift for {name}")
                self.assertEqual(sm._rel_path("src/a.py", str(root)), "src/a.py")
            finally:
                os.chdir(cwd)
        finally:
            sm.clear_publish_ignore_overlay()

    def test_guard_hint_reuse_keeps_canonical_key(self):
        root = self.tmp
        sm.pin_publish_ignore_overlay(root, sr.load_project_ignore(root))
        try:
            for rel in ("src/a.py", "alias/a.py"):
                orig = root / rel
                sm.set_publish_resolved_hint(orig, orig.resolve())
                try:
                    self.assertEqual(sm._rel_path(str(orig), str(root)),
                                     self._head_key(str(orig)),
                                     f"hint key drift for {rel}")
                finally:
                    sm.clear_publish_resolved_hint()
        finally:
            sm.clear_publish_ignore_overlay()


class JunctionAliasProductionTests(unittest.TestCase):
    """Audit F1/F2 production pins: an in-root junction alias to a globally
    ignored dir must behave EXACTLY like HEAD on full and fast publishes, and
    a canonical-target omission must remove the alias record."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf1r2_jalias_")).resolve()
        (self.tmp / "src").mkdir()
        (self.tmp / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
        (self.tmp / "src" / "b.py").write_text("B = 2\n", encoding="utf-8")
        (self.tmp / "keep.py").write_text("K = 3\n", encoding="utf-8")
        (self.tmp / "build").mkdir()
        (self.tmp / "build" / "a.py").write_text("A = 9\n", encoding="utf-8")
        if not _junction(self.tmp / "build", self.tmp / "alias"):
            self.skipTest("junction creation unavailable")

    def tearDown(self):
        import shutil
        try:
            (self.tmp / "alias").rmdir()
        except OSError:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_full_fast_consistency_alias_to_ignored_dir(self):
        root = self.tmp
        index = sm._reindex_from_disk(root)
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths=None)
        full = _paths(root)
        # HEAD keeps alias/a.py on BOTH paths: the gate sees the alias spelling.
        self.assertIn("alias/a.py", full)
        (root / "keep.py").write_text("K = 4\n", encoding="utf-8")
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths={"keep.py": "modified"})
        fast = _paths(root)
        self.assertEqual(full, fast,
                         "F2: fast gate judged the RESOLVED path and dropped the alias")

    def test_canonical_target_omission_removes_alias_record(self):
        root = self.tmp
        index = sm._reindex_from_disk(root)
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths=None)
        self.assertIn("alias/a.py", _paths(root))
        index["snapshot_omitted_files"] = {"build/a.py": "unreadable"}
        (root / "keep.py").write_text("K = 5\n", encoding="utf-8")
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths={"keep.py": "modified"})
        self.assertNotIn("alias/a.py", _paths(root),
                         "F1: canonical omission build/a.py failed to drop the alias record")

    def test_case_variant_changed_paths_honors_canonical_omission(self):
        root = self.tmp
        index = sm._reindex_from_disk(root)
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths=None)
        index["snapshot_omitted_files"] = {"src/a.py": "unreadable"}
        index["files"].pop("src/a.py", None)
        (root / "src" / "a.py").write_text("A = 7\n", encoding="utf-8")
        (root / "keep.py").write_text("K = 6\n", encoding="utf-8")
        # Production capture feeds the ORIGINAL spelling; HEAD canonicalizes it
        # in the membership check so the omitted src/a.py stays out.
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None,
                            changed_paths={"SRC/A.PY": "modified", "keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("SRC/A.PY", paths,
                         "F1: case-variant changed_paths smuggled the omitted file in")
        self.assertNotIn("src/a.py", paths)


class LeafCaseCanonicalTests(unittest.TestCase):
    """Audit CR5 (round 3): the FINAL filename component must be canonical
    too. The round-2 slice kept parts[-1] verbatim, so after a pin learned
    directory 'src' via resolve(src/a.py), the spelling src/B.PY returned
    'src/B.PY' while HEAD returned 'src/b.py' -- a DIFFERENT basename than
    the learned one, escaping the canon memo's normcase masking. Exact
    case-sensitive dictionary membership (omitted files / changed_paths)
    then diverged from HEAD."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf1r3_leaf_")).resolve()
        (self.tmp / "src").mkdir()
        (self.tmp / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
        (self.tmp / "src" / "b.py").write_text("B = 2\n", encoding="utf-8")
        (self.tmp / "keep.py").write_text("K = 3\n", encoding="utf-8")
        sm.clear_rel_path_root_cache()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        sm.clear_rel_path_root_cache()
        sm.clear_publish_ignore_overlay()

    def test_learned_dir_then_case_variant_OTHER_basename_equals_head(self):
        # The EXACT auditor probe: learn src/a.py first, then ask src/B.PY
        # (basename b.py was never resolved under this spelling).
        root = self.tmp
        sm.pin_publish_ignore_overlay(root, sr.load_project_ignore(root))
        try:
            # learn directory + leaf a.py through a real resolve (fallback path)
            learned = sm._rel_path(str(root / "src" / "a.py"), str(root))
            self.assertEqual(learned, "src/a.py")
            # now the case-variant of a DIFFERENT basename
            got = sm._rel_path(str(root / "src" / "B.PY"), str(root))
            head = str((root / "src" / "B.PY").resolve().relative_to(root.resolve())).replace("\\", "/")
            self.assertEqual(got, head,
                             "CR5: leaf case not canonicalized (expected src/b.py)")
            self.assertEqual(got, "src/b.py")
            # and the memo must serve the canonical key afterwards, exactly
            self.assertEqual(sm._rel_path(str(root / "src" / "B.PY"), str(root)), "src/b.py")
        finally:
            sm.clear_publish_ignore_overlay()

    def test_case_variant_leaf_via_guard_hint_equals_head(self):
        # The gate hints the ORIGINAL spelling's resolve; the key must still
        # be canonical (hint path), and a later case-variant ask must agree.
        root = self.tmp
        sm.pin_publish_ignore_overlay(root, sr.load_project_ignore(root))
        try:
            orig = root / "src" / "b.py"
            sm.set_publish_resolved_hint(orig, orig.resolve())
            try:
                self.assertEqual(sm._rel_path(str(orig), str(root)), "src/b.py")
            finally:
                sm.clear_publish_resolved_hint()
            got = sm._rel_path(str(root / "src" / "B.PY"), str(root))
            self.assertEqual(got, "src/b.py")
        finally:
            sm.clear_publish_ignore_overlay()

    def test_production_case_variant_changed_paths_other_basename_omission(self):
        # Production shape: omission src/b.py, changed_paths carries src/B.PY
        # AFTER a full publish learned src/a.py + src/b.py canonically.
        root = self.tmp
        index = sm._reindex_from_disk(root)
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None, changed_paths=None)
        self.assertIn("src/b.py", _paths(root))
        index["snapshot_omitted_files"] = {"src/b.py": "unreadable"}
        index["files"].pop("src/b.py", None)
        (root / "src" / "b.py").write_text("B = 9\n", encoding="utf-8")
        (root / "keep.py").write_text("K = 6\n", encoding="utf-8")
        ss.publish_snapshot(root, include_file=_include(root, index),
                            index=None,
                            changed_paths={"src/B.PY": "modified", "keep.py": "modified"})
        paths = _paths(root)
        self.assertNotIn("src/B.PY", paths,
                         "CR5: case-variant leaf of another basename smuggled the omitted file in")
        self.assertNotIn("src/b.py", paths)
        self.assertIn("src/a.py", paths)


class RootKeyIdentityTests(unittest.TestCase):
    """Audit CR7 (round 5): the ROOT ITSELF must key as "." exactly like
    HEAD's str(Path.relative_to(...)). The round-4 string slice joined an
    empty relative-parts tuple to "" (analyze_file(root, root)["file"]
    regressed "." -> ""). Four spellings x pinned/unpinned, exact equality."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lf1r5_rootkey_")).resolve()
        (self.tmp / "child").mkdir()
        (self.tmp / "child" / "f.py").write_text("F = 1\n", encoding="utf-8")
        sm.clear_rel_path_root_cache()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        sm.clear_rel_path_root_cache()
        sm.clear_publish_ignore_overlay()

    def _spellings(self):
        r = str(self.tmp)
        return [r, r + "\\", r + "\\child/..", r + "\\."]

    def test_root_spellings_key_as_dot_unpinned(self):
        for sp in self._spellings():
            head = str(Path(sp).resolve().relative_to(self.tmp.resolve())).replace("\\", "/")
            self.assertEqual(head, ".")
            self.assertEqual(sm._rel_path(sp, str(self.tmp)), ".",
                             f"CR7: root spelling {sp!r} must key as '.'")

    def test_root_spellings_key_as_dot_pinned(self):
        root = self.tmp
        sm.pin_publish_ignore_overlay(root, sr.load_project_ignore(root))
        try:
            # learn a child first so the memo is populated
            self.assertEqual(sm._rel_path(str(root / "child" / "f.py"), str(root)), "child/f.py")
            for sp in self._spellings():
                self.assertEqual(sm._rel_path(sp, str(root)), ".",
                                 f"CR7: pinned root spelling {sp!r} must key as '.'")
        finally:
            sm.clear_publish_ignore_overlay()


class CrossRootProofIsolationTests(unittest.TestCase):
    """Audit CR8 (round 5): a canonical proof learned under root A must
    never verify a chain under root B. Auditor case: pin A learns A/src/a.py;
    root B has a junction src -> build; while pin A is still active,
    _rel_path(B/src/a.py, B) without a hint must return B's CANONICAL
    'build/a.py' (HEAD/r2/r3), not A's proven 'src/a.py' (r4 defect)."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="lf1r5_xroot_")).resolve()
        self.root_a = self.base / "A"
        self.root_b = self.base / "B"
        (self.root_a / "src").mkdir(parents=True)
        (self.root_a / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
        (self.root_b / "build").mkdir(parents=True)
        (self.root_b / "build" / "a.py").write_text("A = 2\n", encoding="utf-8")
        if not _junction(self.root_b / "build", self.root_b / "src"):
            self.skipTest("junction creation unavailable")
        sm.clear_rel_path_root_cache()

    def tearDown(self):
        import shutil
        try:
            (self.root_b / "src").rmdir()
        except OSError:
            pass
        shutil.rmtree(self.base, ignore_errors=True)
        sm.clear_rel_path_root_cache()
        sm.clear_publish_ignore_overlay()

    def test_other_root_while_pin_active_resolves_own_junction(self):
        sm.pin_publish_ignore_overlay(self.root_a, sr.load_project_ignore(self.root_a))
        try:
            # learn A/src/a.py under pin A
            self.assertEqual(sm._rel_path(str(self.root_a / "src" / "a.py"), str(self.root_a)),
                             "src/a.py")
            # now ask root B's junction spelling WITHOUT a hint, pin A active
            got = sm._rel_path(str(self.root_b / "src" / "a.py"), str(self.root_b))
            head = str((self.root_b / "src" / "a.py").resolve().relative_to(self.root_b.resolve())).replace("\\", "/")
            self.assertEqual(head, "build/a.py")
            self.assertEqual(got, "build/a.py",
                             "CR8: root A's src proof leaked into root B's junction chain")
        finally:
            sm.clear_publish_ignore_overlay()

    def test_cross_root_canonical_omission_production(self):
        # Production shape: publish under root B with omission build/a.py
        # while a pin for root A is active in the same thread; the alias
        # record src/a.py must canonicalize to build/a.py and be dropped.
        root_b = self.root_b
        index = sm._reindex_from_disk(root_b)
        ss.publish_snapshot(root_b, include_file=_include(root_b, index),
                            index=None, changed_paths=None)
        self.assertIn("src/a.py", _paths(root_b))
        sm.pin_publish_ignore_overlay(self.root_a, sr.load_project_ignore(self.root_a))
        try:
            sm._rel_path(str(self.root_a / "src" / "a.py"), str(self.root_a))
            index["snapshot_omitted_files"] = {"build/a.py": "unreadable"}
            (root_b / "build" / "a.py").write_text("A = 9\n", encoding="utf-8")
            ss.publish_snapshot(root_b, include_file=_include(root_b, index),
                                index=None, changed_paths={"build/a.py": "modified"})
            paths = _paths(root_b)
            self.assertNotIn("src/a.py", paths,
                             "CR8: cross-root proof kept the omitted junction record")
            self.assertNotIn("build/a.py", paths)
        finally:
            sm.clear_publish_ignore_overlay()


class RootCanonAuditTests(unittest.TestCase):
    """Audit CR9 (round 6): the canon memo must key on (resolved_root,
    file spelling). The auditor's six RootCanonAudit cases, rebuilt as
    permanent pins: ancestor-root stale key, three nested roots, foreign
    root after dirs.clear(), after the 8192 rollover, unrelated root must
    raise ValueError, and the production cross-root canonical omission.
    Same resolved root under a different case spelling must still hit."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="lf1r6_canon_")).resolve()
        # base/B/A/src/a.py -- three nested roots: A, B, base
        self.root_a = self.base / "B" / "A"
        (self.root_a / "src").mkdir(parents=True)
        (self.root_a / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
        (self.base / "keep.py").write_text("K = 1\n", encoding="utf-8")
        self.unrelated = Path(tempfile.mkdtemp(prefix="lf1r6_unrel_")).resolve()
        sm.clear_rel_path_root_cache()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.base, ignore_errors=True)
        shutil.rmtree(self.unrelated, ignore_errors=True)
        sm.clear_rel_path_root_cache()
        sm.clear_publish_ignore_overlay()

    def _pin(self):
        sm.pin_publish_ignore_overlay(self.root_a, sr.load_project_ignore(self.root_a))
        # learn A/src/a.py under root A
        self.assertEqual(sm._rel_path(str(self.root_a / "src" / "a.py"), str(self.root_a)),
                         "src/a.py")

    def test_same_file_ancestor_root_key(self):
        self._pin()
        try:
            f = str(self.root_a / "src" / "a.py")
            root_b = self.base / "B"
            head = str(Path(f).resolve().relative_to(root_b.resolve())).replace("\\", "/")
            self.assertEqual(sm._rel_path(f, str(root_b)), head,
                             "CR9: ancestor root served root A's stale canon key")
            self.assertEqual(head, "A/src/a.py")
        finally:
            sm.clear_publish_ignore_overlay()

    def test_three_nested_roots(self):
        self._pin()
        try:
            f = str(self.root_a / "src" / "a.py")
            for root, expect in [(self.root_a, "src/a.py"),
                                 (self.base / "B", "A/src/a.py"),
                                 (self.base, "B/A/src/a.py")]:
                head = str(Path(f).resolve().relative_to(root.resolve())).replace("\\", "/")
                self.assertEqual(head, expect)
                self.assertEqual(sm._rel_path(f, str(root)), expect,
                                 f"CR9: nested root {root} served a stale key")
        finally:
            sm.clear_publish_ignore_overlay()

    def test_foreign_root_after_dirs_clear(self):
        self._pin()
        try:
            dirs = getattr(sm._publish_ignore_pin, "dirs", None)
            self.assertIsNotNone(dirs)
            dirs.clear()
            f = str(self.root_a / "src" / "a.py")
            root_b = self.base / "B"
            self.assertEqual(sm._rel_path(f, str(root_b)), "A/src/a.py",
                             "CR9: canon hit survived dirs.clear() for a foreign root")
        finally:
            sm.clear_publish_ignore_overlay()

    def test_foreign_root_after_dirs_rollover(self):
        self._pin()
        try:
            dirs = getattr(sm._publish_ignore_pin, "dirs", None)
            self.assertIsNotNone(dirs)
            # force the bounded-cache rollover
            for i in range(sm._REL_PATH_DIR_CACHE_MAX + 10):
                dirs[(("rollover", str(i)), "x")] = "x"
            f = str(self.root_a / "src" / "a.py")
            root_b = self.base / "B"
            self.assertEqual(sm._rel_path(f, str(root_b)), "A/src/a.py",
                             "CR9: canon hit survived the dirs rollover for a foreign root")
        finally:
            sm.clear_publish_ignore_overlay()

    def test_unrelated_root_still_raises(self):
        self._pin()
        try:
            f = str(self.root_a / "src" / "a.py")
            with self.assertRaises(ValueError,
                                   msg="CR9: unrelated root served a stale key instead of raising"):
                sm._rel_path(f, str(self.unrelated))
        finally:
            sm.clear_publish_ignore_overlay()

    def test_same_root_case_variant_still_hits(self):
        self._pin()
        try:
            f = str(self.root_a / "src" / "a.py")
            # same resolved root, different case spelling of the ROOT argument
            got = sm._rel_path(f, str(self.root_a).upper())
            self.assertEqual(got, "src/a.py",
                             "CR9: same resolved root under case-variant spelling must hit")
        finally:
            sm.clear_publish_ignore_overlay()

    def test_full_publish_cross_root_canonical_omission(self):
        # Production: pin A active (learned A/src/a.py), then a FULL publish
        # of root B (=base) whose INDEX omits A/src/a.py (canonical from B's
        # viewpoint: B/A/src/a.py). HEAD's manifest keeps only keep.py.
        self._pin()
        try:
            root_b = self.base
            index = sm._reindex_from_disk(root_b)
            # omit the canonical-from-B key
            index["snapshot_omitted_files"] = {"B/A/src/a.py": "unreadable"}
            index["files"].pop("B/A/src/a.py", None)
            ss.publish_snapshot(root_b, include_file=_include(root_b, index),
                                index=None, changed_paths=None)
            paths = _paths(root_b)
            self.assertNotIn("B/A/src/a.py", paths,
                             "CR9: production cross-root omission ignored (stale canon key)")
            self.assertIn("keep.py", paths)
        finally:
            sm.clear_publish_ignore_overlay()


if __name__ == "__main__":
    unittest.main()