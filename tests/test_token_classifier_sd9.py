"""SD-9: a bare "token" substring must not classify a parser error as auth.

Measured defect: PowerShell parser failures ("Unexpected token ')' ...",
"MissingExpressionAfterToken") contain the substring "token", so
_infer_error_name answered MUTATION_TOKEN_REQUIRED and _ca_guidance inserted
the fetch-token note -- sending a CA to fetch a token for a syntax error.
Both sites now share ONE narrowed auth-context matcher (_is_auth_token_error).
PINNED: genuine auth-token errors still classify; the SD-4 race branch, the
permission branch and the R43.3 stale branch keep their order and behavior.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import orchestrator_server as srv  # noqa: E402

_PS_UNEXPECTED = "At line:1 char:31 Unexpected token ')' in expression or statement."
_FETCH_NOTE = "Fetch GET /api/token"


class TestParserErrorsAreNotAuth:
    def test_powershell_unexpected_token_is_not_mutation_token_required(self):
        assert srv._infer_error_name("run_ps1_script", _PS_UNEXPECTED) != (
            "MUTATION_TOKEN_REQUIRED")

    def test_powershell_unexpected_token_falls_to_tool_error(self):
        assert srv._infer_error_name("run_ps1_script", _PS_UNEXPECTED) == "TOOL_ERROR"

    def test_missing_expression_after_token_is_not_auth(self):
        err = "MissingExpressionAfterToken: parse error at line 3"
        assert srv._infer_error_name("run_ps1_script", err) != "MUTATION_TOKEN_REQUIRED"
        assert srv._infer_error_name("run_ps1_script", err) == "TOOL_ERROR"

    def test_guidance_note_not_inserted_for_parser_errors(self):
        for err in (_PS_UNEXPECTED, "MissingExpressionAfterToken"):
            guidance = srv._ca_guidance("run_ps1_script", err)
            assert not any(_FETCH_NOTE in n for n in guidance["notes"]), err
            assert guidance["error_name"] != "MUTATION_TOKEN_REQUIRED"


class TestGenuineAuthStillClassifies:
    @pytest.mark.parametrize("err", [
        "MUTATION_TOKEN_REQUIRED",
        "token required",
        "mutation token missing",
        "X-Orchestrator-Token header missing",
        "token expired",
        "missing token",
    ])
    def test_real_auth_errors_still_mutation_token_required(self, err):
        assert srv._infer_error_name("write_fix", err) == "MUTATION_TOKEN_REQUIRED"

    @pytest.mark.parametrize("err", [
        "MUTATION_TOKEN_REQUIRED",
        "token required",
        "X-Orchestrator-Token header missing",
    ])
    def test_guidance_note_inserted_for_real_auth_errors(self, err):
        guidance = srv._ca_guidance("write_fix", err)
        assert guidance["notes"][0].startswith(_FETCH_NOTE)
        assert guidance["error_name"] == "MUTATION_TOKEN_REQUIRED"

    def test_both_sites_share_one_matcher(self):
        """ONE definition; the classifier and the notes builder call the same helper."""
        src = Path(srv.__file__).read_text(encoding="utf-8", errors="ignore")
        assert src.count("def _is_auth_token_error(") == 1
        assert src.count("_is_auth_token_error(") == 3
        assert 'if "token" in lower' not in src


class TestPinnedBranchOrder:
    def test_sd4_race_branch_still_wins_over_permission(self):
        err = ("could not capture a stable version of x.py: "
               "[Errno 13] Permission denied")
        assert srv._infer_error_name("search_code", err) == "SNAPSHOT_CAPTURE_RACE"

    def test_permission_branch_still_wins_over_token(self):
        err = "Permission denied reading file; token required"
        assert srv._infer_error_name("read_file_range", err) == "FILE_ACCESS_DENIED"

    def test_r43_3_stale_branch_unchanged(self):
        assert srv._infer_error_name("search_code", "stale index snapshot") == "STALE_INDEX"
        assert srv._infer_error_name("search_code", "index needs refresh") == "STALE_INDEX"
        assert srv._infer_error_name("search_code", "stale snapshot") == "TOOL_ERROR"
