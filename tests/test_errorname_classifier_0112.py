"""ERRORNAME classifier family fix (01/12) -- two-direction pins per branch.

Claim standard: TOOLA_ERRORNAME_MISLABEL_CLAIM_MUSE1_20261201.md (museR audit,
verified CONFIRMED by ClauLTN). WHY: _infer_error_name matched bare topic
substrings over script stdout/stderr (SD-1 chain), so a dir listing earned
BACKUP_REQUIRED, the JSON key "stale_index": false earned STALE_INDEX, an
index-record mtime dump earned FILE_CHANGED_OUTSIDE_ORCHESTRATOR, a script
TypeError traceback earned UNSUPPORTED_FIELD, and foreign/test "permission
denied" text earned FILE_ACCESS_DENIED -- with wrong ca_next_action guidance.
The repair anchors each branch to messages ToolA itself writes (SD-9
narrowed-matcher pattern, _is_auth_token_error precedent).

Mislabel fixtures are the VERBATIM reason text of the cited sessions.db events
(read-only extract 2026-12-01, ids in the constant names). Genuine fixtures are
verbatim producer messages (file:line cited) or verbatim event reasons that
were classified CORRECTLY and must stay correct.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import orchestrator_server as srv  # noqa: E402

# --- verbatim event reasons (sessions.db, read-only) ---
_R_3496073 = "site cbm_cycle_point :: {'ok': False, 'error_name': 'INVALID_PROJECT_PATH', 'error': 'project_path is not an existing directory: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_emd49y9/parent/21. ToolQ (TQ) Did you mean: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_e\nFAIL graph site cbm_analysis_view :: {'ok': False, 'error_name': 'INVALID_PROJECT_PATH', 'error': 'project_path is not an existing directory: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_emd49y9/parent/21. ToolQ (TQ) Did you mean: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_e\nFAIL graph site cbm_test_gap :: {'ok': False, 'error_name': 'INVALID_PROJECT_PATH', 'error': 'project_path is not an existing directory: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_emd49y9/parent/21. ToolQ (TQ) Did you mean: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_e\nFAIL graph site cbm_quality_gate :: {'ok': False, 'error_name': 'INVALID_PROJECT_PATH', 'error': 'project_path is not an existing directory: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_emd49y9/parent/21. ToolQ (TQ) Did you mean: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_e\nFAIL graph site cbm_what_if :: {'ok': False, 'error_name': 'INVALID_PROJECT_PATH', 'error': 'project_path is not an existing directory: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_emd49y9/parent/21. ToolQ (TQ) Did you mean: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_e\nFAIL graph site cbm_evolution :: {'ok': False, 'error_name': 'INVALID_PROJECT_PATH', 'error': 'project_path is not an existing directory: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_emd49y9/parent/21. ToolQ (TQ) Did you mean: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_e\nFAIL graph site cbm_dsm :: {'ok': False, 'error_name': 'INVALID_PROJECT_PATH', 'error': 'project_path is not an existing directory: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_emd49y9/parent/21. ToolQ (TQ) Did you mean: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_e\nPROBE_TEMP_DIR=C:\\Users\\ADMIN\\AppData\\Local\\Temp\\fc4-probe-_emd49y9\nCHECKS 10 / 20 ALL False"
_R_3496094 = "oolQ?'}\nPASS graph site cbm_dsm :: {'ok': False, 'error_name': 'INVALID_PROJECT_PATH', 'error': 'project_path is not an existing directory: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_emd49y9/parent/21. ToolQ (TQ) Did you mean: C:/Users/ADMIN/AppData/Local/Temp/fc4-probe-_emd49y9/parent/21. ToolQ?'}\nPASS valid graph path has no suffix\nPASS valid git_status root has no suggestion :: resolved=D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\nFAIL find_symbol not-found suffix/error_name :: {\"ok\": false, \"error\": \"Path not found: C:\\\\Users\\\\ADMIN\\\\AppData\\\\Local\\\\Temp\\\\fc4-probe-_emd49y9\\\\parent\\\\21. ToolQ (TQ) Did you mean: C:\\\\Users\\\\ADMIN\\\\AppData\\\\Local\\\\Temp\\\\fc4-probe-_emd49y9\\\\parent\\\\21. ToolQ?\", \"error_name\": \"PATH_NOT_FOUND\", \"retryable\": false, \"path\": \"C:\\\\Users\\\\ADMIN\\\\AppData\\\\Local\\\\Temp\\\\fc4-probe-_emd49y9\\\\parent\\\\21. ToolQ (TQ)\", \"hint\": \"Pass an absolute path, or pass project_path pointing at the project root.\", \"ca_next_action\": \"verify_path_or_pass_project_path_with_relative_path\"}\nFAIL search_code not-found suffix/error_name :: {\"ok\": false, \"error\": \"Path not found: C:\\\\Users\\\\ADMIN\\\\AppData\\\\Local\\\\Temp\\\\fc4-probe-_emd49y9\\\\parent\\\\21. ToolQ (TQ) Did you mean: C:\\\\Users\\\\ADMIN\\\\AppData\\\\Local\\\\Temp\\\\fc4-probe-_emd49y9\\\\parent\\\\21. ToolQ?\", \"error_name\": \"PATH_NOT_FOUND\", \"tried_paths\": [\"C:\\\\Users\\\\ADMIN\\\\AppData\\\\Local\\\\Temp\\\\fc4-probe-_emd49y9\\\\parent\\\\21. ToolQ (TQ)\", null], \"ca_next_action\": \"verify_path_or_pass_project_path_with_relative_path\", \"hint\": \"Pass path as absolute OR pair (project_path, path) where path is relative to project root.\"}\nPASS valid search_code path success has no suffix :: {\"ok\": true, \"results\": [], \"count\": 0, \"mode\": \"text\", \"max_results\": 50, \"max_context_lines\": 1, \"bounded\": true, \"snapshot_id\": \"v1-ca2f2257b86a226bf3d57f30ac1bcd603d85675850c60c6afddd75fd1e34be9b\", \"stale_index\": false, \"stale_reconcile\": {\"applied\": false, \"reason\": \"snapshot_clean\", \"stopped_r\nCHECKS 18 / 20 ALL False"
_R_3496133 = "PASS unique exact match\nPASS ambiguous exact duplicate candidates return None\nPASS prefix-only candidate rejected\nPASS no-parenthetical returns None\nPASS missing parent returns None\nPASS only one parenthetical stripped\nPASS valid annotated graph path has no suffix :: {\"ok\": true, \"result\": {\"enabled\": true, \"db_present\": false, \"integrity\": \"unknown\", \"nodes\": 0, \"edges\": 0, \"files\": 0, \"last_run\": null, \"stale_files\": null, \"extractor_version\": \"ast-p0-v9-js-imports-are-modules\", \"t\nFAIL graph site cbm_index\nFAIL graph site cbm_graph_status\nFAIL graph site cbm_cycle_point\nFAIL graph site cbm_analysis_view\nFAIL graph site cbm_test_gap\nFAIL graph site cbm_quality_gate\nFAIL graph site cbm_what_if\nFAIL graph site cbm_evolution\nFAIL graph site cbm_dsm\nPASS valid graph path has no suffix\nPASS valid git_status root has no suggestion :: D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\nFAIL git not-found suffix/error_name :: fatal: not a git repository (or any of the parent directories): .git\nFAIL find_symbol not-found suffix/error_name :: {\"ok\": true, \"results\": [], \"count\": 0, \"source\": \"walk\", \"stale_index\": null, \"stale_index_reason\": \"index_unavailable\"}\nFAIL search_code not-found suffix/error_name :: {\"ok\": true, \"results\": [], \"count\": 0, \"mode\": \"text\", \"max_results\": 50, \"max_context_lines\": 1, \"bounded\": true, \"snapshot_id\": \"v1-b9d820d281a3a18af551a4d7b823ddf6250c8995cbe840e3c43bcfe0e0e6de55\", \"stale_index\": false}\nPASS valid search_code path has no suffix :: {\"ok\": true, \"results\": [], \"count\": 0, \"mode\": \"text\", \"max_results\": 50, \"max_context_lines\": 1, \"bounded\": true, \"snapshot_id\": \"v1-a4379498a80814bee65c127ee9c1aad85e5a1afdf14ea8b1d95c018fa14d4328\"\nCHECKS 10 / 22 ALL False"
_R_3496235 = "a\").mkdir()\n        # stripped name \"21. ToolQ\" matches exactly one child, not the prefix sibling\n        got = _suggest_project_path(str(tree / \"21. ToolQ (TQ)\"))\n>       assert Path(got) == tree / \"21. ToolQ\"\n               ^^^^^^^^^\n\ntests\\test_project_path_suggest_fc4.py:53: \n_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _\nC:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\pathlib.py:1162: in __init__\n    super().__init__(*args)\n_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _\n\nself = <[AttributeError(\"'WindowsPath' object has no attribute '_raw_paths'\") raised in repr()] WindowsPath object at 0x16a06cb8f90>\nargs = (None,), paths = [], arg = None, path = None\n\n    def __init__(self, *args):\n        paths = []\n        for arg in args:\n            if isinstance(arg, PurePath):\n                if arg._flavour is not self._flavour:\n                    # GH-103631: Convert separators for backwards compatibility.\n                    paths.append(arg.as_posix())\n                else:\n                    paths.extend(arg._raw_paths)\n            else:\n                try:\n                    path = os.fspath(arg)\n                except TypeError:\n                    path = arg\n                if not isinstance(path, str):\n>                   raise TypeError(\n                        \"argument should be a str or an os.PathLike \"\n                        \"object where __fspath__ returns a str, \"\n                        f\"not {type(path).__name__!r}\")\nE                   TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not 'NoneType'\n\nC:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\pathlib.py:373: TypeError\n=========================== short test summary info ===========================\nFAILED tests/test_project_path_suggest_fc4.py::TestTheHelper::test_prefix_or_substring_is_not_a_match\n1 failed, 15 passed in 0.48s"
_R_3496248 = "PASS success-path suggestion absent\nFAIL no-match message unchanged :: project_path is not an existing directory: C:/Users/ADMIN/AppData/Local/Temp/tmpz46j22ak/parent/99 Nope (X)\nFAIL existing non-git root has no suggestion :: GIT_COMMAND_FAILED|fatal: not a git repository (or any of the parent directories): .git\nCHECKS 1 / 3 ALL False"
_R_3517635 = "......F................................................................. [ 72%]\n............................                                             [100%]\n================================== FAILURES ===================================\n_ TestUnreadableQuarantine.test_unreadable_fresh_capture_quarantines_and_publish_succeeds _\n\nself = <test_snapshot_lock_quarantine.TestUnreadableQuarantine testMethod=test_unreadable_fresh_capture_quarantines_and_publish_succeeds>\n\n    def test_unreadable_fresh_capture_quarantines_and_publish_succeeds(self) -> None:\n        # FRESH capture: no prior snapshot exists, so no record can be reused;\n        # the deny is active during the actual byte read (counter asserted).\n        denied: list = []\n        with self._deny_held_lock_reads(denied):\n            snapshot_id = self._publish()\n        self.assertGreaterEqual(len(denied), 1, \"capture was reused, not fresh -- vacuous test\")\n        manifest = self._manifest(snapshot_id)\n        paths = {record[\"path\"] for record in manifest[\"files\"]}\n        self.assertEqual(paths, {\"a.py\", \"b.py\"})\n        omitted = manifest.get(\"snapshot_omitted_files\")\n        self.assertIsInstance(omitted, dict)\n        self.assertIn(\"held.lock\", omitted)\n        self.assertIn(\"Permission denied\", omitted[\"held.lock\"])\n        # Readable files stay fully searchable in the published generation.\n        with snapshots.pin_current_snapshot(self.root) as pin:\n>           self.assertEqual(pin.read_bytes(\"a.py\"), b\"ALPHA_TOKEN = 1\\n\")\nE           AssertionError: b'ALPHA_TOKEN = 1\\r\\n' != b'ALPHA_TOKEN = 1\\n'\n\ntests\\test_snapshot_lock_quarantine.py:128: AssertionError\n=========================== short test summary info ===========================\nFAILED tests/test_snapshot_lock_quarantine.py::TestUnreadableQuarantine::test_unreadable_fresh_capture_quarantines_and_publish_succeeds\n1 failed, 99 passed in 25.92s"
_R_3518920 = "ee_publishes_keep_disclosing_then_self_heal FAILED [100%]\n\n================================== FAILURES ===================================\n_ TestCarryForwardLifecycle.test_write_path_three_publishes_keep_disclosing_then_self_heal _\n\nself = <test_snapshot_lock_quarantine.TestCarryForwardLifecycle testMethod=test_write_path_three_publishes_keep_disclosing_then_self_heal>\n\n    def test_write_path_three_publishes_keep_disclosing_then_self_heal(self) -> None:\n        denied: list = []\n        index = self._index()\n        with self._deny_held_lock_reads(denied):\n            # Publish 1: fresh full walk -- capture fails, quarantine recorded.\n            first = self._publish(index=index)\n            self._assert_disclosed(self._manifest(first))\n            self.assertIn(\"held.lock\", index.get(\"snapshot_omitted_files\", {}))\n            # Publish 2: incremental fast path touching a DIFFERENT file. The\n            # held lock is never re-captured here; the omission must survive.\n            (self.root / \"a.py\").write_bytes(b\"ALPHA_TOKEN = 11\\n\")\n            index = self._index(relatives=(\"a.py\", \"b.py\"))\n            index[\"snapshot_omitted_files\"] = {\"held.lock\": \"held by writer\"}\n            second = self._publish(index=index, changed_paths={\"a.py\": \"modified\"})\n            self.assertNotEqual(second, first)\n>           self._assert_disclosed(self._manifest(second))\n\ntests\\test_snapshot_lock_quarantine.py:339: \n_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _\ntests\\test_snapshot_lock_quarantine.py:308: in _assert_disclosed\n    self.assertIn(\"Permission denied\", omitted[\"held.lock\"])\nE   AssertionError: 'Permission denied' not found in 'held by writer'\n=========================== short test summary info ===========================\nFAILED tests/test_snapshot_lock_quarantine.py::TestCarryForwardLifecycle::test_write_path_three_publishes_keep_disclosing_then_self_heal\n======================== 1 failed, 11 passed in 1.10s ========================="
_R_3519005 = "Traceback (most recent call last):\n  File \"<string>\", line 12, in <module>\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\9a60570e6c5e54b5.py\", line 63, in <module>\n    index = idx((\"a.py\", \"b.py\", \"held.lock\"))\n            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\9a60570e6c5e54b5.py\", line 47, in idx\n    payload = p.read_bytes()\n              ^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\pathlib.py\", line 1019, in read_bytes\n    with self.open(mode='rb') as f:\n         ^^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\pathlib.py\", line 1013, in open\n    return io.open(self, mode, buffering, encoding, errors, newline)\n           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\nPermissionError: [Errno 13] Permission denied: 'C:\\\\Users\\\\ADMIN\\\\AppData\\\\Local\\\\Temp\\\\snapshot_lock_probe_idyq060y\\\\held.lock'"
_R_3519332 = "Traceback (most recent call last):\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\blind-lockfix-r2-real-win32_456854d4f8ac6e48.py\", line 20, in denied\n    try:p.read_bytes()\n        ^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\pathlib.py\", line 1019, in read_bytes\n    with self.open(mode='rb') as f:\n         ^^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\pathlib.py\", line 1013, in open\n    return io.open(self, mode, buffering, encoding, errors, newline)\n           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\nPermissionError: [Errno 13] Permission denied: 'C:\\\\Users\\\\ADMIN\\\\AppData\\\\Local\\\\Temp\\\\lockfix_r2_real_search_1j8263gd\\\\held.lock'\n\nDuring handling of the above exception, another exception occurred:\n\nTraceback (most recent call last):\n  File \"<string>\", line 12, in <module>\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\blind-lockfix-r2-real-win32_456854d4f8ac6e48.py\", line 111, in <module>\n    lifecycle(False);lifecycle(True)\n    ^^^^^^^^^^^^^^^^\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\blind-lockfix-r2-real-win32_456854d4f8ac6e48.py\", line 61, in lifecycle\n    out['initial_denied']=denied(lock)\n                          ^^^^^^^^^^^^\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\blind-lockfix-r2-real-win32_456854d4f8ac6e48.py\", line 22, in denied\n    assert e.winerror==32,repr(e)\n           ^^^^^^^^^^^^^^\nAssertionError: PermissionError(13, 'Permission denied')"
_R_3522448 = "ls: cannot open file '/root/workspace/laya-rerank': Permission denied\nls: cannot access '/home/ubuntu/workspace/laya-rerank': No such file or directory\nls: cannot access '/workspace/laya-rerank': No such file or directory"
_R_3522495 = "ls: cannot open file '/root/workspace/laya-rerank': Permission denied\nls: cannot access '/home/ubuntu/workspace/laya-rerank': No such file or directory\nls: cannot access '/workspace/laya-rerank': No such file or directory"
_R_3576528 = "Traceback (most recent call last):\n  File \"<string>\", line 12, in <module>\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\audit-xingchi3-mutants-corrected_30d11ac3026c5ce8.py\", line 14, in <module>\n    if name=='escape_both':replace(code/'orchestrator/search_snapshots.py','_keep = (not _rpath.is_symlink()\\n                                         and _resolved.is_relative_to(root)\\n                                         and include_file(_resolved))','_keep = include_file(_resolved)')\n                           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n...[truncated 300 chars]...\nst_scripts\\audit-xingchi3-mutants-corrected_30d11ac3026c5ce8.py\", line 8, in replace\n    out=api('write_fix',{'project_path':str(W),'file_path':rel,'start_line':start,'end_line':end,'new_content':base64.b64encode(new.encode()).decode(),'content_encoding':'base64','fields':'ok,validation,error_name'});assert out.get('ok'),out\n                                                                                                                                                                                                                                ^^^^^^^^^^^^^\nAssertionError: {'ok': False, 'error_name': 'SYNTAX_ERROR_PRE_WRITE', 'error': \"line 1151: expected 'except' or 'finally' block\", 'fields_unknown': ['validation'], 'fields_unknown_hint': 'These fields= keys are not in this response; the result is NOT empty because of them. fields_available lists the keys that do exist, (top) being the top level.', 'fields_available': {'(top)': ['accepted_fields', 'ca_guidance', 'ca_next_action', 'clean', 'detail', 'draft', 'draft_expires_in_sec', 'draft_id', 'draft_tool', 'error', 'error_name', 'failed_parts', 'file_level_errors', 'generation', 'ok', 'operation_attempts', 'operation_id', 'part_size', 'parts_total', 'payload_example', 'phase', 'retry_sequence', 'target_file', 'total_lines', '...+1 more']}}"
_R_3598247 = "oom-test-p4-8942\n12/01/2026  03:28 AM    <DIR>          plan\n10/22/2026  09:13 AM            74,163 PLAN-group3-20261022.md\n10/21/2026  09:33 AM             5,137 PLN-point-losses-museR-20261021.md\n10/07/2026  08:25 PM               721 probe_dsm.py\n10/07/2026  08:26 PM             1,690 probe_dsm2.py\n10/07/2026  08:26 PM             1,226 probe_dsm3.py\n10/23/2026  04:44 PM             3,867 PROMPT-muse2-update-museR-cutp1-20261023.md\n12/01/2026  03:28 AM    <DIR>          prompts\n12/01/2026  05:25 AM                27 qwen4_prep65_probe.txt\n10/07/2026  07:39 PM             1,072 README.md\n10/21/2026  03:03 PM             7,040 REHEARSAL-REPORT-manage-agent-20261021.md\n10/21/2026  10:36 AM             6,081 REPORT-difseed-toola-raudit-20261021.md\n10/21/2026  09:11 AM            16,158 REPORT-museR-full-benchmark-20261021.md\n10/23/2026  01:41 PM             8,547 REPORT-museR-upgrade-impl-20261023.md\n10/20/2026  09:07 PM            15,293 REPORT-ToolQ-querypath-audit-20261020.md\n10/21/2026  10:00 AM             4,812 RESULTS-planfloor-museR-20261021.md\n11/19/2026  11:36 AM            28,713 RULE.md\n12/01/2026  03:28 AM    <DIR>          skill\n12/01/2026  03:28 AM    <DIR>          skill-backup-2026-10-11\n12/01/2026  03:28 AM    <DIR>          skills\n12/01/2026  03:28 AM    <DIR>          snapshots-group3-20261022\n12/01/2026  03:28 AM    <DIR>          snapshots-manage-agent-20261021\n10/22/2026  03:29 PM            26,000 TONG-KET-campaign-group3-20261022.md\n10/21/2026  12:35 PM            29,359 VERDICT-museR-final-20261021.md\n10/08/2026  04:41 PM                 6 _laya_probe2.txt\n10/08/2026  04:27 PM                30 _laya_write_probe.txt\n              33 File(s)        471,302 bytes\n\n Directory of D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\n\n\n Directory of D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\n\n\n Directory of D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\n\nFile Not Found"
_R_3599947 = "Traceback (most recent call last):\n  File \"<string>\", line 12, in <module>\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\delta_xingchi3_setup_cost_retry_1a6bdc05028eb26a.py\", line 3, in <module>\n    headers={'X-Agent-Id':'xingchi3','Content-Type':'application/json'};path=pack/'delta_xingchi3_setup_cost.json';status=json.load(urllib.request.urlopen(urllib.request.Request('http://localhost:8083/api/write_status?project_path='+urllib.parse.quote(str(h))+'&file_path='+urllib.parse.quote(str(path)),headers=headers)));print('PREWRITE_STATUS',json.dumps({k:status.get(k) for k in ('ok','commit_state','safe_to_retry','ca_next_action')}),flush=True)\n                                                                                                                                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\urllib\\request.py\", line 215, in urlopen\n    return opener.open(url, data, timeout)\n           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\urllib\\request.py\", line 521, in open\n    response = meth(req, response)\n               ^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\urllib\\request.py\", line 630, in http_response\n    response = self.parent.error(\n               ^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\urllib\\request.py\", line 559, in error\n    return self._call_chain(*args)\n           ^^^^^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\urllib\\request.py\", line 492, in _call_chain\n    result = func(*args)"
_R_3600209 = "Traceback (most recent call last):\n  File \"<string>\", line 12, in <module>\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\delta_xingchi3_report_69f3a018d861b9f4.py\", line 48, in <module>\n    heads={'X-Agent-Id':'xingchi3'};import urllib.request,base64;json.load(urllib.request.urlopen(urllib.request.Request('http://localhost:8083/api/tools/write_new_file/schema',headers=heads)));body={'project_path':str(h),'path':str(out),'new_content':base64.b64encode(report.encode('ascii')).decode(),'content_encoding':'base64'};print(json.dumps(json.load(urllib.request.urlopen(urllib.request.Reque\n...[truncated 738 chars]...\n^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\urllib\\request.py\", line 215, in urlopen\n    return opener.open(url, data, timeout)\n           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\urllib\\request.py\", line 521, in open\n    response = meth(req, response)\n               ^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\urllib\\request.py\", line 630, in http_response\n    response = self.parent.error(\n               ^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\urllib\\request.py\", line 559, in error\n    return self._call_chain(*args)\n           ^^^^^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\urllib\\request.py\", line 492, in _call_chain\n    result = func(*args)\n             ^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\urllib\\request.py\", line 639, in http_error_default\n    raise HTTPError(req.full_url, code, msg, hdrs, fp)\nurllib.error.HTTPError: HTTP Error 429: Too Many Requests"
_R_3600541 = "Traceback (most recent call last):\n  File \"<string>\", line 12, in <module>\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\delta_xingchi3_report_copy_canonical_efe20ae338da145a.py\", line 2, in <module>\n    src=pathlib.Path(r'C:\\Users\\ADMIN\\TOOLA_EXP_2911\\audit_pack_loopfix1_delta_0112\\delta_xingchi3_report.md');data=src.read_bytes();p=r'D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\41. CLAUDELTNAI\\TOOLA_EXP_2911\\audit_pack_loopfix1_delta_0112\\delta_xingchi3_report.md';heads={'X-Agent-Id':'xingchi3','Content-Type':'application/json'};json.load(urllib.request.urlopen(urllib.request.Request('http://localhost:8083/api/tools/write_new_file/schema',headers=heads)));body={'project_path':r'D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\41. CLAUDELTNAI','path':p,'new_content':base64.b64encode(data).decode(),'content_encoding':'base64'};print(json.dumps(json.load(urllib.request.urlopen(urllib.request.Request('http://localhost:8083/api/call/write_new_file?fields=ok,file,bytes_written,validation,operation_id,error,error_name',headers=heads,data=json.dumps(body).encode()),timeout=600))))\n                                                                                                                    ^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\pathlib.py\", line 1019, in read_bytes\n    with self.open(mode='rb') as f:\n         ^^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\pathlib.py\", line 1013, in open\n    return io.open(self, mode, buffering, encoding, errors, newline)\n           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\nFileNotFoundError: [Errno 2] No such file or directory: 'C:\\\\Users\\\\ADMIN\\\\TOOLA_EXP_2911\\\\audit_pack_loopfix1_delta_0112\\\\delta_xingchi3_report.md'"
_R_3602982 = ".rce', ...}, 'src/b.py': {'complexity_score': 0, 'encoding': 'utf-8', 'extension': '.py', 'group': 'source', ...}}, ...}\nrecords = [{'blob_sha256': '218f30a494325c96293443e49a065bfc29388c86c443c318e1d51328fad714dd', 'index_hash': '218b6088aeac271e78abb5f7eee09cb6', 'mtime': 1796094651.4772177, 'mtime_ns': 1796094651477217700, ...}]\n\n    def _validate_index_against_records(\n        index: dict[str, Any] | None,\n        records: list[dict[str, Any]],\n    ) -> tuple[dict[str, Any], bool]:\n        if index is None:\n            return {}, False\n        stable = _stable_index(index)\n        index_files = stable.get(\"files\")\n        if not isinstance(index_files, dict):\n            raise SnapshotIntegrityError(\"authoritative snapshot INDEX must contain a files object\")\n    \n        normalized_index: dict[str, tuple[str, dict[str, Any]]] = {}\n        for raw_path, raw_info in index_files.items():\n            relative = _normalize_relative_path(str(raw_path))\n            key = relative.casefold()\n            if key in normalized_index:\n                raise SnapshotPathCollision(f\"duplicate/colliding INDEX path: {raw_path!r}\")\n            if not isinstance(raw_info, dict):\n                raise SnapshotIntegrityError(f\"INDEX entry is not an object: {relative}\")\n            normalized_index[key] = (relative, raw_info)\n    \n        record_map = {record[\"path\"].casefold(): record for record in records}\n        if set(normalized_index) != set(record_map):\n            missing = sorted(record_map.keys() - normalized_index.keys())[:10]\n            extra = sorted(normalized_index.keys() - record_map.keys())[:10]\n>           raise SnapshotIntegrityError(\n                f\"INDEX/manifest file set mismatch: missing={missing}, extra={extra}\",\n            )\nE           orchestrator.search_snapshots.SnapshotIntegrityError: INDEX/manifest file set mismatch: missing=[], extra=['src/a.py', 'src/b.py']\n\norchestrator\\search_snapshots.py:407: SnapshotIntegrityError\n7 failed, 38 passed in 4.09s"
_R_3604193 = "Traceback (most recent call last):\n  File \"<string>\", line 12, in <module>\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\21. ToolQ\\.orchestrator_cache\\test_scripts\\p2n01-red-old-mechanism_42c9625847da359d.py\", line 62, in <module>\n    p = subprocess.run([str(venv), \"-B\", \"-c\", child, str(repo/\"bin\"), str(repo/\"tests\")],\n                                                          ~~~~^~~~~~\nTypeError: unsupported operand type(s) for /: 'str' and 'str'"
_R_3604390 = "Traceback (most recent call last):\n  File \"<string>\", line 12, in <module>\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\21. ToolQ\\.orchestrator_cache\\test_scripts\\p1c-r11-repro_7629f1f8cfc98dd8.py\", line 50, in <module>\n    p = subprocess.run([str(venv), \"-B\", \"-c\", child, str(repo/\"bin\"), str(repo/\"tests\")],\n                                                          ~~~~^~~~~~\nTypeError: unsupported operand type(s) for /: 'str' and 'str'"
_R_3604492 = "Traceback (most recent call last):\n  File \"<string>\", line 12, in <module>\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\21. ToolQ\\.orchestrator_cache\\test_scripts\\p2n01-green-after-fallback_a02dd55256cf3c91.py\", line 49, in <module>\n    p = subprocess.run([str(venv), \"-B\", \"-c\", child, str(repo/\"bin\")],\n                                                          ~~~~^~~~~~\nTypeError: unsupported operand type(s) for /: 'str' and 'str'"
_R_3608045 = "S ===================================\n_ GateTimeVerificationTests.test_equal_stat_parent_junction_requires_independent_containment _\n\nself = <test_fc10_loopfix_stage2_3011.GateTimeVerificationTests testMethod=test_equal_stat_parent_junction_requires_independent_containment>\n\n    def test_equal_stat_parent_junction_requires_independent_containment(self):\n        # S2B-01: parent src swapped for an ESCAPING junction; the outside\n        # leaves carry the prior records' exact (mtime_ns, size). With a\n        # PERMISSIVE callback only containment can drop them.\n        root = self.tmp\n        index = _seed(root)\n        _fast_publish(root, index, None)\n        prior = self._prior_records(root)\n>       self._stamp_outside_equal(root, prior)\n\ntests\\test_fc10_loopfix_stage2_3011.py:455: \n_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _\ntests\\test_fc10_loopfix_stage2_3011.py:445: in _stamp_outside_equal\n    self.assertEqual((self.outside / name).stat().st_size, rec[\"size\"])\nE   AssertionError: 6 != 7\n_ GateTimeVerificationTests.test_parent_swap_after_proof_before_gate_production_callback _\n\nself = <test_fc10_loopfix_stage2_3011.GateTimeVerificationTests testMethod=test_parent_swap_after_proof_before_gate_production_callback>\n\n    def test_parent_swap_after_proof_before_gate_production_callback(self):\n        # S2B-02: TOCTOU -- the parent swap happens AFTER the publish-start\n        # seam (seed) but BEFORE the gate, with the PRODUCTION callback.\n        root = self.tmp\n        index = _seed(root)\n        _fast_publish(root, index, None)\n        prior = self._prior_records(root)\n>       self._stamp_outside_equal(root, prior)\n\ntests\\test_fc10_loopfix_stage2_3011.py:475: \n_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _\ntests\\test_fc10_loopfix_stage2_3011.py:445: in _stamp_outside_equal\n    self.assertEqual((self.outside / name).stat().st_size, rec[\"size\"])\nE   AssertionError: 6 != 7\n2 failed, 46 passed in 4.91s"
_R_3617388 = "Traceback (most recent call last):\n  File \"<string>\", line 12, in <module>\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\audit-s2r3b-perf_63866dc84021fbb7.py\", line 46, in <module>\n    run_all()\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\audit-s2r3b-perf_63866dc84021fbb7.py\", line 38, in run_all\n    row=bench_once(stage,shape,(i*997+13)%5913);trials.append(row);print('PERF',json.dumps(row),flush=True)\n        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\audit-s2r3b-perf_63866dc84021fbb7.py\", line 13, in bench_once\n    changed_path=paths0[changed_i];old=changed_path.read_bytes();new=old[:-1]+bytes([old[-1]^1]) if old else b'x';idx=sm._reindex_from_disk(root);key=changed_path.relative_to(root).as_posix();begin=changed_path.stat();changed_path.write_bytes(new);os.utime(changed_path,ns=(begin.st_atime_ns,begin.st_mtime_ns+1000000));idx['files'][key]=sm._index_file_entry(changed_path,root) if hasattr(sm,'_index_file_entry') else idx['files'].get(key,{});# make index fields from source's on-disk form\n                                                                                                                                                                                                                                                                                                                                                  ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\nTypeError: _index_file_entry() takes 1 positional argument but 2 were given"
_R_3617697 = "Traceback (most recent call last):\n  File \"<string>\", line 12, in <module>\n  File \"D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\test_scripts\\audit-s2r3b-investigate-fixture_d62b55e68648d42c.py\", line 7, in <module>\n    p=root/rec['path'];data=p.read_bytes();print(json.dumps\n...[truncated 464 chars]...\n^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n  File \"C:\\Users\\ADMIN\\AppData\\Roaming\\uv\\python\\cpython-3.12-windows-x86_64-none\\Lib\\json\\__init__.py\", line 234, in dumps\n    return cls(\n           ^^^^\nTypeError: JSONEncoder.__init__() got an unexpected keyword argument 'flush'"
_R_3618325 = "File \"<string>\", line 1\n    import sqlite3, heapq; from collections import Counter; from datetime import datetime; db=r'D:\\0. TRIEN\\1. DATA\\DATA\\5. VIBE APP\\1. APP\\8. ToolA\\project-orchestrator\\.orchestrator_cache\\sessions.db'; c=sqlite3.connect('file:'+db+'?mode=ro', uri=True); rows=c.execute('SELECT tool, project_path, started_at, finished_at, status, operation_id FROM write_operations').fetchall(); print('N', len(rows)); def ts(v):     try:         return float(v)     except Exception:         return datetime.fromisoformat(str(v).replace('Z','+00:00')).timestamp() r2=[] for (t,p,s,f,st,oid) in rows:     if s and f:         r2.append((ts(s), ts(f), t, p, st, oid)) r2.sort(); print('PARSE_OK', len(r2)); print('TIME_RANGE', r2[0][0], r2[-1][0]); active=[]; pairs=0; ex=[] for (s,f,t,p,st,oid) in r2:     while active and active[0][0] <= s:         heapq.heappop(active)     for (ef,ep,et,eoid) in active:         if ep != p:             pairs += 1             if len(ex) < 10:                 ex.append((et, eoid, ep, t, oid, p, round(min(f,ef)-s,3)))     heapq.heappush(active,(f,p,t,oid)) print('CROSS_PROJECT_OVERLAP_PAIRS', pairs); print('TOP_PROJECTS', Counter([r[3] for r in r2]).most_common(5)); print('TOOLS', Counter([r[2] for r in r2]).most_common(10)); [print('EX', e) for e in ex]\n                                                                                                                                                                                                                                                                                                                                                                                                                    ^^^\nSyntaxError: invalid syntax"
_R_3233702 = "[Errno 13] Permission denied: 'C:\\\\Users\\\\ADMIN\\\\AppData\\\\Local\\\\Temp\\\\opencode'"
_R_3420318 = "Pre-run backup FAILED, so the destructive command was not executed."
_R_3245927 = "Unsupported runtime: venv"
_R_3597891 = "UNSUPPORTED_MODE: content"
_R_3224678 = "File modified outside Orchestrator since last read token. Re-read file before writing."

# --- genuine ToolA-authored messages (producer cited) ---
_BACKUP_GATE = "Backup required before destructive changes"  # orchestrator_server.py:17188
_BACKUP_FAILED = "Pre-run backup FAILED, so the destructive command was not executed."  # code_tools.py:9832
_BACKUP_RAISED = "Pre-run backup raised, so the destructive command was not executed: disk full"  # code_tools.py:9816
_STALE_QUERY_INDEX = "INDEX stale; refresh_project_map required before query_index"  # code_tools.py:7949
_STALE_ENSURE_FRESH = ("Index stale; re-seed or cache_delta before symbol validation. "
                       "Never refresh_project_map on a large root such as [A:P].")  # fileops/common.py:388
_STALE_AFTER_REFRESH = "INDEX still stale after auto-refresh"  # code_tools.py:7991
_FILE_CHANGED = ("File modified outside Orchestrator since last read token. "
                 "Re-read file before writing.")  # write/core.py:1013
_PPR_GATE = "Unable to determine project root; please provide project_path"  # orchestrator_server.py:17289
_PPR_COPY_SRC = "src is relative and project_path is required to resolve it"  # write/copy_file.py:20
_PPR_COPY_DST = "dst is relative and project_path is required to resolve it"  # write/copy_file.py:31
_PPR_P5 = "Relative file_path requires absolute project_path"  # tools_upgrade_p5.py:32
_UF_S4 = "Unsupported field(s) for 'manage_agent': bogus_param"  # orchestrator_server.py:16872
_UF_MODE = "UNSUPPORTED_MODE: content"  # tools/search.py:1701
_UF_RUNTIME = "Unsupported runtime: venv"  # code_tools.py:9957
_UF_SHELL = "Unsupported shell_mode='weird'"  # code_tools.py:5645
_UF_KW_NO_SCRIPT = "JSONEncoder.__init__() got an unexpected keyword argument 'flush'"
_FAD_WORKFLOW = "permission denied while reading workflow state file"  # code_tools.py:4335


def _infer(tool, err):
    return srv._infer_error_name(tool, err)


class TestFA1TypeErrorTracebackNotUnsupportedField:
    """F-A1: events 3604193/3604390/3604492 -- script TypeError 'unsupported
    operand type(s)' traceback must not earn the TOOL schema name."""

    @pytest.mark.parametrize("eid", [3604193, 3604390, 3604492])
    def test_mislabel_now_tool_error(self, eid):
        reason = globals()["_R_%d" % eid]
        assert _infer("run_project_test_script", reason) == "TOOL_ERROR"


class TestFA31UnexpectedKeywordInScriptContext:
    """F-A31: event 3617697 -- 'unexpected keyword argument' inside a script
    traceback is the SCRIPT's TypeError, not this tool's schema."""

    def test_mislabel_now_tool_error(self):
        assert _infer("run_project_test_script", _R_3617697) == "TOOL_ERROR"

    def test_genuine_dispatcher_typeerror_still_unsupported_field(self):
        # No traceback/File-frame context: a tool-call TypeError stays schema.
        assert _infer("run_project_test_script", _UF_KW_NO_SCRIPT) == "UNSUPPORTED_FIELD"

    def test_toola_marker_wins_even_inside_script_output(self):
        err = 'Traceback (most recent call last):\n  File "x.py", line 1\n' + _UF_S4
        assert _infer("run_project_test_script", err) == "UNSUPPORTED_FIELD"


class TestFA26ProjectPathBranch:
    """F-A26: 8/8 historical PROJECT_PATH_REQUIRED were mislabels; the branch
    now fires only on ToolA's own missing-root messages."""

    @pytest.mark.parametrize("eid", [3496073, 3496235, 3496248, 3576528,
                                     3599947, 3600209, 3600541, 3618325])
    def test_all_eight_mislabels_now_tool_error(self, eid):
        reason = globals()["_R_%d" % eid]
        tool = "run_project_command" if eid == 3618325 else "run_project_test_script"
        assert _infer(tool, reason) == "TOOL_ERROR"

    @pytest.mark.parametrize("msg", [_PPR_GATE, _PPR_COPY_SRC, _PPR_COPY_DST, _PPR_P5])
    def test_genuine_messages_still_project_path_required(self, msg):
        assert _infer("write_fix", msg) == "PROJECT_PATH_REQUIRED"

    def test_bare_topic_word_no_longer_fires(self):
        assert _infer("run_project_command",
                      "SELECT project_path FROM write_operations") == "TOOL_ERROR"


class TestFA27MtimeDumpNotFileChanged:
    """F-A27: events 3602982/3608045/3617388 -- 'mtime' inside an index-record
    dump / test prose is not a write-token conflict."""

    @pytest.mark.parametrize("eid", [3602982, 3608045, 3617388])
    def test_mislabel_now_tool_error(self, eid):
        assert _infer("run_project_test_script", globals()["_R_%d" % eid]) == "TOOL_ERROR"

    def test_genuine_write_core_message_still_file_changed(self):
        assert _infer("write_fix", _FILE_CHANGED) == "FILE_CHANGED_OUTSIDE_ORCHESTRATOR"

    def test_genuine_event_3224678_still_file_changed(self):
        assert _infer("write_fix", _R_3224678) == "FILE_CHANGED_OUTSIDE_ORCHESTRATOR"

    def test_bare_mtime_no_longer_fires(self):
        assert _infer("run_project_test_script",
                      "records = [{'mtime': 1796094651.47}]") == "TOOL_ERROR"


class TestFA28DirListingNotBackupRequired:
    """F-A28: event 3598247 -- a dir listing containing 'skill-backup-*' is not
    a backup-policy refusal. The only wrong-guidance event that reached a CA."""

    def test_mislabel_now_tool_error(self):
        assert _infer("run_project_command", _R_3598247) == "TOOL_ERROR"

    @pytest.mark.parametrize("msg", [_BACKUP_GATE, _BACKUP_FAILED, _BACKUP_RAISED])
    def test_genuine_messages_still_backup_required(self, msg):
        assert _infer("run_project_command", msg) == "BACKUP_REQUIRED"

    def test_genuine_event_3420318_still_backup_required(self):
        assert _infer("run_ps1_script", _R_3420318) == "BACKUP_REQUIRED"

    def test_guidance_backup_note_only_for_genuine_message(self):
        note = "Call backup_status first"
        g_bad = srv._ca_guidance("run_project_command", _R_3598247)
        assert g_bad["error_name"] == "TOOL_ERROR"
        assert not any(note in n for n in g_bad["notes"])
        assert g_bad["ca_next_action"] != "backup_status"
        g_good = srv._ca_guidance("run_project_command", _BACKUP_GATE)
        assert g_good["error_name"] == "BACKUP_REQUIRED"
        assert any(note in n for n in g_good["notes"])
        assert g_good["ca_next_action"] == "backup_status"


class TestFA29StaleIndexJsonKeyNotStaleIndex:
    """F-A29: events 3496094/3496133 -- the JSON key '"stale_index": false'
    ASSERTS the index is not stale; the pair-substring branch fired anyway."""

    @pytest.mark.parametrize("eid", [3496094, 3496133])
    def test_mislabel_now_tool_error(self, eid):
        assert _infer("run_project_test_script", globals()["_R_%d" % eid]) == "TOOL_ERROR"

    @pytest.mark.parametrize("msg", [_STALE_QUERY_INDEX, _STALE_ENSURE_FRESH,
                                     _STALE_AFTER_REFRESH,
                                     "stale index snapshot", "index needs refresh"])
    def test_genuine_messages_still_stale_index(self, msg):
        assert _infer("search_code", msg) == "STALE_INDEX"

    def test_json_key_false_alone_no_longer_fires(self):
        assert _infer("run_project_test_script",
                      '{"stale_index": false, "stale_reconcile": {"applied": false}}') == "TOOL_ERROR"

    def test_sd9_stale_snapshot_still_tool_error(self):
        assert _infer("search_code", "stale snapshot") == "TOOL_ERROR"


class TestFA30PermissionDeniedProvenance:
    """F-A30: test/foreign output containing 'permission denied' is not an ACL
    refusal by ToolA. Anchored to the OS Errno-13 form and ToolA read prose.
    TRADE-OFF (documented): events 3522448/3522495 (foreign-host ls output)
    now fall to TOOL_ERROR -- their text is genuine ls stderr, but ToolA cannot
    distinguish foreign ls from a local ACL refusal by substring alone; the
    anchored Errno-13 form keeps every measured genuine ToolA case correct."""

    @pytest.mark.parametrize("eid", [3517635, 3518920, 3522448, 3522495])
    def test_test_and_foreign_output_now_tool_error(self, eid):
        tool = "run_project_command"
        assert _infer(tool, globals()["_R_%d" % eid]) == "TOOL_ERROR"

    def test_genuine_write_fix_errno13_event_3233702_still_file_access_denied(self):
        assert _infer("write_fix", _R_3233702) == "FILE_ACCESS_DENIED"

    @pytest.mark.parametrize("eid", [3519005, 3519332])
    def test_script_traceback_with_real_errno13_keeps_os_error_name(self, eid):
        # Deliberate: '[Errno 13] Permission denied' is the OS error string
        # itself (a real ACL refusal the script hit), not a topic word.
        assert _infer("run_project_test_script", globals()["_R_%d" % eid]) == "FILE_ACCESS_DENIED"

    def test_genuine_workflow_state_prose_still_file_access_denied(self):
        assert _infer("workflow_status", _FAD_WORKFLOW) == "FILE_ACCESS_DENIED"

    def test_sd9_permission_over_token_order_kept(self):
        err = "Permission denied reading file; token required"
        assert _infer("read_file_range", err) == "FILE_ACCESS_DENIED"

    def test_sd4_race_precedence_over_errno13_kept(self):
        err = ("could not capture a stable version of x.py: "
               "[Errno 13] Permission denied")
        assert _infer("search_code", err) == "SNAPSHOT_CAPTURE_RACE"

    def test_guidance_no_permission_action_for_test_output(self):
        for eid in (3517635, 3518920):
            g = srv._ca_guidance("run_project_command", globals()["_R_%d" % eid])
            assert g["error_name"] == "TOOL_ERROR"
            assert g["ca_next_action"] != "check_file_permissions_or_run_with_access_to_project"


class TestGenuineUnsupportedMarkers:
    """The 3 historically-correct UNSUPPORTED_FIELD events keep their name."""

    def test_event_3245927_unsupported_runtime(self):
        assert _infer("run_project_test_script", _R_3245927) == "UNSUPPORTED_FIELD"

    def test_event_3597891_unsupported_mode(self):
        assert _infer("search_code", _R_3597891) == "UNSUPPORTED_FIELD"

    @pytest.mark.parametrize("msg", [_UF_S4, _UF_MODE, _UF_RUNTIME, _UF_SHELL])
    def test_producer_messages_still_unsupported_field(self, msg):
        assert _infer("manage_agent", msg) == "UNSUPPORTED_FIELD"

    def test_content_encoding_message_not_unsupported_field(self):
        # Event 3606008: the tool sets INVALID_CONTENT_ENCODING itself (immunity);
        # the inferrer must not claim UNSUPPORTED_FIELD for this text.
        assert _infer("write_new_file", "Unsupported content_encoding: utf-8") != "UNSUPPORTED_FIELD"


class TestWrongGuidanceEventsCorrected:
    """Acceptance #4: the events whose wrong ca_next_action reached a CA."""

    def test_3618325_no_set_project_path_root(self):
        g = srv._ca_guidance("run_project_command", _R_3618325)
        assert g["error_name"] == "TOOL_ERROR"
        assert g["ca_next_action"] != "set_project_path_root"

    def test_3598247_no_backup_status(self):
        g = srv._ca_guidance("run_project_command", _R_3598247)
        assert g["ca_next_action"] != "backup_status"

    @pytest.mark.parametrize("eid", [3517635, 3518920])
    def test_permission_events_no_check_permissions(self, eid):
        g = srv._ca_guidance("run_project_command", globals()["_R_%d" % eid])
        assert g["ca_next_action"] != "check_file_permissions_or_run_with_access_to_project"


class TestFB1TimedOutDetail:
    """F-B1: the SD-1 timeout fallback names configured timeout + elapsed."""

    def test_both_facts_named(self):
        assert srv._timed_out_detail({"duration_seconds": 12.5}, {"timeout": 30}) == (
            "timed out; configured timeout=30s; elapsed=12.5s")

    def test_elapsed_only(self):
        assert srv._timed_out_detail({"duration_seconds": 3.0}, {}) == "timed out; elapsed=3.0s"

    def test_configured_only(self):
        assert srv._timed_out_detail({}, {"timeout": 60}) == "timed out; configured timeout=60s"

    def test_neither_fact_degrades_to_old_constant(self):
        assert srv._timed_out_detail({}, {}) == "timed out"
        assert srv._timed_out_detail({}, None) == "timed out"

    def test_non_dict_result_is_safe(self):
        assert srv._timed_out_detail(None, {"timeout": 5}) == "timed out; configured timeout=5s"

    def test_sd1_chain_wired_to_helper(self):
        src = Path(srv.__file__).read_text(encoding="utf-8", errors="ignore")
        assert src.count("def _timed_out_detail(") == 1
        assert "_timed_out_detail(_result, body)" in src
        assert '("timed out" if _result.get("timed_out")' not in src


class TestUntouchedBranchesKeepBehavior:
    @pytest.mark.parametrize("err,name", [
        ("active session required", "ACTIVE_SESSION_REQUIRED"),
        ("session not found", "SESSION_NOT_FOUND"),
        ("invalid profile name", "RUN_TEST_PROFILE_INVALID"),
        ("wrong arguments", "WRONG_ARGUMENTS"),
        ("missing required positional argument", "WRONG_ARGUMENTS"),
        ("json decode failure", "WRONG_ARGUMENTS"),
    ])
    def test_untouched(self, err, name):
        assert _infer("run_project_command", err) == name

    def test_unsupported_dry_run_branch(self):
        assert srv._infer_error_name("write_fix_html", "dry_run is not allowed",
                                     {"dry_run": True}) == "UNSUPPORTED_DRY_RUN"

    def test_empty_error_still_tool_error(self):
        assert _infer("run_project_command", "") == "TOOL_ERROR"


class TestEN01DeleteFileRelativeGuard:
    """EN-01 (round 2, blind audit CHANGES REQUESTED): delete_file's relative-path
    guard (write/core.py:2755) returns a bare dict with NO error_name, so the
    classifier is its only namer. Round 1's narrow marker missed it; the broad
    "project_path is required" stem covers it AND copy_file's "...to resolve it"
    forms. Two directions pinned: the real producer message earns
    PROJECT_PATH_REQUIRED + set_project_path_root guidance; the 8 historical
    script-text mislabels (pinned above) stay TOOL_ERROR."""

    _PRODUCER = "project_path is required when file_path is relative"  # write/core.py:2755

    def test_producer_message_named_project_path_required(self):
        assert _infer("delete_file", self._PRODUCER) == "PROJECT_PATH_REQUIRED"

    def test_producer_guidance_set_project_path_root(self):
        g = srv._ca_guidance("delete_file", self._PRODUCER)
        assert g["error_name"] == "PROJECT_PATH_REQUIRED"
        assert g["ca_next_action"] == "set_project_path_root"

    def test_real_handler_guard_reaches_classifier_with_producer_text(self):
        # Call the REAL handler (guard returns before any resolve/delete) and
        # feed its actual error text through the classifier -- no fixture drift.
        import asyncio
        from orchestrator.tools.write.core import delete_file
        answer = json.loads(asyncio.run(delete_file("rel.txt", project_path="")))
        assert answer.get("ok") is False
        assert "error_name" not in answer  # bare dict: classifier is the only namer
        assert answer["error"] == self._PRODUCER
        assert _infer("delete_file", answer["error"]) == "PROJECT_PATH_REQUIRED"

    def test_copy_file_forms_still_covered_by_broad_stem(self):
        for msg in (_PPR_COPY_SRC, _PPR_COPY_DST):
            assert _infer("copy_file", msg) == "PROJECT_PATH_REQUIRED"

    @pytest.mark.parametrize("eid", [3496073, 3496235, 3496248, 3576528,
                                     3599947, 3600209, 3600541, 3618325])
    def test_historical_mislabels_stay_tool_error_under_broad_stem(self, eid):
        reason = globals()["_R_%d" % eid]
        tool = "run_project_command" if eid == 3618325 else "run_project_test_script"
        assert _infer(tool, reason) == "TOOL_ERROR"

    def test_broad_stem_absent_from_all_census_mislabel_reasons(self):
        # Counting fact guard: none of the 29 verbatim fixtures contains the stem.
        for name, val in list(globals().items()):
            if name.startswith("_R_") and isinstance(val, str):
                assert "project_path is required" not in val.lower(), name

# --- UF-RESIDUAL ev 3646688 (claim muse1 02/12 + amendment 03/12) ---
# Verbatim reason of sessions.db ev 3646688 (qwen4, run_project_test_script,
# 2026-12-02T01:24:33, 6627 ms), leader read-only extract 03/12:
# TOOLA_EXP_2911/ufresidual_ev3646688_fixture.json -- 1402 chars,
# sha256 4b7a6b60737f6d4a88b787e795228dd3d62ce5cae3850b18a295645f699b9bb6.
# pytest FAILURES output QUOTES the test's own fixture string mid-line; the
# bare-substring marker arm stamped this assertion failure UNSUPPORTED_FIELD.
_R_3646688 = "...F.................................                               [100%]\n================================== FAILURES ===================================\n_ Fc31SchemaRejectPersistenceTests.test_unsupported_field_reject_persists_error_row _\n\nself = <test_fc31_schema_reject_persist.Fc31SchemaRejectPersistenceTests testMethod=test_unsupported_field_reject_persists_error_row>\n\n    def test_unsupported_field_reject_persists_error_row(self):\n        srv._fc31_persist_schema_reject(\n            \"search_code\",\n            {\"project_path\": str(self.project), \"bogus_param\": 1},\n            \"UNSUPPORTED_FIELD\",\n            \"Unsupported field(s) for search_code: bogus_param\",\n            \"agent-fc31\",\n        )\n        self._drain()\n        self.assertEqual(len(self.committed), 1)\n        args, kwargs = self.committed[0]\n        self.assertEqual(args[1], \"search_code\")\n        self.assertEqual(args[5], \"error\")\n        self.assertEqual(args[3].get(\"error_name\"), \"UNSUPPORTED_FIELD\")\n>       self.assertTrue(args[3].get(\"schema_reject\"))\nE       AssertionError: None is not true\n\ntests\\test_fc31_schema_reject_persist.py:63: AssertionError\n=========================== short test summary info ===========================\nFAILED tests/test_fc31_schema_reject_persist.py::Fc31SchemaRejectPersistenceTests::test_unsupported_field_reject_persists_error_row\n1 failed, 36 passed, 5 subtests passed in 5.47s"


class TestUFResidualEv3646688LineAnchoredMarker:
    """UF-RESIDUAL (amendment A1 option b): a _UNSUPPORTED_FIELD_MARKERS entry
    fires only when it OPENS a ToolA-authored error line (leading whitespace
    stripped). The ev 3646688 payload carries NO _SCRIPT_OUTPUT_MARKERS, so
    extending the sibling `not _script_output` guard alone could not fix it
    (pinned by test_no_script_output_markers_in_payload below). Genuine
    producer messages (S4 / UNSUPPORTED_MODE / Unsupported runtime /
    Unsupported shell_mode) are whole-line texts and keep UNSUPPORTED_FIELD;
    a ToolA line embedded in script output keeps it too (existing FA31 pin)."""

    def test_fixture_is_verbatim(self):
        import hashlib
        assert len(_R_3646688) == 1402
        assert hashlib.sha256(_R_3646688.encode("utf-8")).hexdigest() == (
            "4b7a6b60737f6d4a88b787e795228dd3d62ce5cae3850b18a295645f699b9bb6")

    def test_no_script_output_markers_in_payload(self):
        low = _R_3646688.lower()
        assert not any(m in low for m in srv._SCRIPT_OUTPUT_MARKERS)

    def test_mislabel_now_tool_error(self):
        assert _infer("run_project_test_script", _R_3646688) == "TOOL_ERROR"

    def test_genuine_s4_search_code_still_unsupported_field(self):
        assert _infer("search_code",
                      "Unsupported field(s) for search_code: bogus_param") == (
                          "UNSUPPORTED_FIELD")

    def test_quoted_fixture_line_alone_is_tool_error(self):
        line = '            "Unsupported field(s) for search_code: bogus_param",'
        assert _infer("run_project_test_script", line) == "TOOL_ERROR"

    def test_toola_line_inside_script_output_still_fires(self):
        err = ('Traceback (most recent call last):\n  File "x.py", line 1\n'
               + _UF_S4)
        assert _infer("run_project_test_script", err) == "UNSUPPORTED_FIELD"
