"""F-C4: did-you-mean on the project-path not-found ERROR path only.

Measured defect: a CA passing an annotated directory name ("21. ToolQ (TQ)")
got a bare "project_path is not an existing directory" with no hint that the
real sibling "21. ToolQ" exists. _suggest_project_path strips ONE trailing
parenthetical and EXACT-matches the children of the parent; a suggestion is
appended ONLY when exactly one child matches. PINNED: error_name unchanged,
truthful message prefix unchanged, success paths never see a suggestion,
no auto-correction.
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from orchestrator.graph.tools import _suggest_project_path  # noqa: E402
import orchestrator.graph.tools as graph_tools  # noqa: E402
import orchestrator.git_tools as git_tools  # noqa: E402
import orchestrator.tools.search as search_tools  # noqa: E402


@pytest.fixture()
def tree(tmp_path):
    (tmp_path / "21. ToolQ").mkdir()
    return tmp_path


class TestTheHelper:
    def test_unique_match_suggests_the_stripped_sibling(self, tree):
        bad = str(tree / "21. ToolQ (TQ)")
        got = _suggest_project_path(bad)
        assert got is not None
        assert Path(got) == tree / "21. ToolQ"

    def test_no_match_returns_none(self, tree):
        assert _suggest_project_path(str(tree / "99. Nope (X)")) is None

    def test_no_parenthetical_returns_none(self, tree):
        # exact-match only: an unannotated wrong name gets no suggestion
        assert _suggest_project_path(str(tree / "21. Tool")) is None
        assert _suggest_project_path(str(tree / "21. ToolQ")) is None

    def test_prefix_or_substring_is_not_a_match(self, tree):
        (tree / "21. ToolQ extra").mkdir()
        # stripped name "21. ToolQ" matches exactly one child, not the prefix sibling
        got = _suggest_project_path(str(tree / "21. ToolQ (TQ)"))
        assert Path(got) == tree / "21. ToolQ"
        # stripped name "21. Tool" matches NO child exactly (only prefixes exist)
        assert _suggest_project_path(str(tree / "21. Tool (TQ)")) is None

    def test_parent_missing_returns_none(self, tmp_path):
        assert _suggest_project_path(
            str(tmp_path / "no-such-parent" / "21. ToolQ (TQ)")) is None

    def test_file_not_directory_is_not_suggested(self, tree):
        (tree / "22. File").write_text("x", encoding="utf-8")
        assert _suggest_project_path(str(tree / "22. File (F)")) is None

    def test_only_one_trailing_parenthetical_is_stripped(self, tree):
        # "(A) (B)" -> strip "(B)" leaves "... (A)" which matches no child
        assert _suggest_project_path(str(tree / "21. ToolQ (A) (B)")) is None

    def test_ambiguous_candidates_return_none(self, tree):
        """F-C4 §3: >1 exact candidates must yield NO suggestion.

        A real filesystem cannot hold two same-named siblings, so os.listdir
        is mocked (graph.tools shares the process-wide os module) to report
        the stripped name twice; len(matches) != 1 must return None.
        """
        from unittest import mock
        bad = str(tree / "21. ToolQ (TQ)")
        with mock.patch("orchestrator.graph.tools.os.listdir",
                        return_value=["21. ToolQ", "21. ToolQ"]):
            assert _suggest_project_path(bad) is None


class TestGraphToolErrorPath:
    def test_cbm_graph_status_appends_suggestion(self, tree):
        # graph tools normalize backslashes (_clean_project_path): pass "/" spelling
        bad = (tree / "21. ToolQ (TQ)").as_posix()
        out = json.loads(asyncio.run(graph_tools.cbm_graph_status(project_path=bad)))
        assert out["ok"] is False
        assert out["error_name"] == "INVALID_PROJECT_PATH"
        assert out["error"].startswith(
            f"project_path is not an existing directory: {bad}")
        expected = " Did you mean: " + (tree / "21. ToolQ").as_posix() + "?"
        assert out["error"].endswith(expected)

    def test_cbm_graph_status_no_match_message_unchanged(self, tree):
        bad = (tree / "99. Nope (X)").as_posix()
        out = json.loads(asyncio.run(graph_tools.cbm_graph_status(project_path=bad)))
        assert out["error"] == f"project_path is not an existing directory: {bad}"
        assert out["error_name"] == "INVALID_PROJECT_PATH"

    def test_cbm_index_appends_suggestion(self, tree):
        bad = (tree / "21. ToolQ (TQ)").as_posix()
        out = json.loads(asyncio.run(graph_tools.cbm_index(project_path=bad)))
        assert out["error_name"] == "INVALID_PROJECT_PATH"
        expected = " Did you mean: " + (tree / "21. ToolQ").as_posix() + "?"
        assert expected in out["error"]

    def test_valid_path_never_gets_a_suggestion(self, tree):
        good = str(tree / "21. ToolQ")
        out = json.loads(asyncio.run(graph_tools.cbm_graph_status(project_path=good)))
        assert "Did you mean" not in json.dumps(out)


class TestGitStatusErrorPath:
    def test_resolve_root_appends_suggestion(self, tree):
        bad = str(tree / "21. ToolQ (TQ)")
        with pytest.raises(git_tools.GitToolError) as caught:
            git_tools.resolve_root(bad)
        assert caught.value.error_name == "PROJECT_PATH_NOT_FOUND"
        assert " Did you mean: " in str(caught.value)
        assert "21. ToolQ" in str(caught.value).split(" Did you mean: ")[1]

    def test_resolve_root_no_match_message_unchanged(self, tree):
        bad = str(tree / "99. Nope (X)")
        with pytest.raises(git_tools.GitToolError) as caught:
            git_tools.resolve_root(bad)
        assert caught.value.error_name == "PROJECT_PATH_NOT_FOUND"
        assert "Did you mean" not in str(caught.value)


class TestSearchErrorPath:
    def test_find_symbol_appends_suggestion(self, tree):
        bad = str(tree / "21. ToolQ (TQ)")
        out = json.loads(asyncio.run(search_tools.find_symbol(
            name="x", path=bad)))
        assert out["ok"] is False
        assert out["error_name"] == "PATH_NOT_FOUND"
        assert out["error"].startswith(f"Path not found: {bad}")
        expected = " Did you mean: " + str(tree / "21. ToolQ") + "?"
        assert expected in out["error"]

    def test_search_code_appends_suggestion(self, tree):
        bad = str(tree / "21. ToolQ (TQ)")
        # selective query: the pre-existing SEARCH_TOO_BROAD guard must not fire
        out = json.loads(asyncio.run(search_tools.search_code(
            query="def unique_marker_fc4", path=bad)))
        assert out["ok"] is False
        assert out["error_name"] == "PATH_NOT_FOUND"
        assert out["error"].startswith(f"Path not found: {bad}")
        expected = " Did you mean: " + str(tree / "21. ToolQ") + "?"
        assert expected in out["error"]

    def test_search_code_no_match_message_unchanged(self, tree):
        bad = str(tree / "99. Nope (X)")
        out = json.loads(asyncio.run(search_tools.search_code(
            query="def unique_marker_fc4", path=bad)))
        assert out["error"] == f"Path not found: {bad}"
        assert out["error_name"] == "PATH_NOT_FOUND"


class TestSuccessPathNeverSuggests:
    """F-C4 round 2: a VALID path must never carry a suggestion, even when
    the helper WOULD find a candidate for it. Kills the mutant that appends
    did-you-mean on the success path too.
    """

    def test_valid_existing_parenthetical_dir_never_suggests(self, tmp_path):
        # BOTH the annotated dir and its stripped sibling exist. The helper
        # HAS a unique candidate for this exact string, but the path EXISTS,
        # so no not-found error fires and no suggestion may be appended.
        (tmp_path / "21. ToolQ").mkdir()
        annotated = tmp_path / "21. ToolQ (TQ)"
        annotated.mkdir()
        from orchestrator.graph.tools import _suggest_project_path
        assert _suggest_project_path(str(annotated)) is not None  # candidate exists
        out = json.loads(asyncio.run(graph_tools.cbm_graph_status(
            project_path=annotated.as_posix())))
        assert "Did you mean" not in json.dumps(out)
        out2 = json.loads(asyncio.run(search_tools.search_code(
            query="def unique_marker_fc4", path=str(annotated))))
        assert "Did you mean" not in json.dumps(out2)
        out3 = json.loads(asyncio.run(search_tools.find_symbol(
            name="unique_marker_fc4", path=str(annotated))))
        assert "Did you mean" not in json.dumps(out3)

    def test_valid_plain_dir_with_sibling_candidate_never_suggests(self, tree):
        # "21. ToolQ" is valid and unannotated; the helper returns None for it
        # (no parenthetical), but the success answer must stay clean anyway.
        good = str(tree / "21. ToolQ")
        out = json.loads(asyncio.run(graph_tools.cbm_graph_status(project_path=good)))
        assert "Did you mean" not in json.dumps(out)
        out2 = json.loads(asyncio.run(search_tools.search_code(
            query="def unique_marker_fc4", path=good)))
        assert "Did you mean" not in json.dumps(out2)
