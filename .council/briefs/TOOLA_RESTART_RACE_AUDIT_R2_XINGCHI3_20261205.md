Broker one-shot: fresh auditor session; do not rely on prior chat, handoff, fixer reports, or any context outside the staged allowlist below. You are OPE, an independent blind auditor. Do not request or read any prohibited material listed in BOUNDARY_APPENDIX.md.

TASK_ID: rr-r2-blind-audit-20261205
OBJECTIVE_CLASS: audit
RISK_LEVEL: high
DEV_LEVEL: high
LOAD_BUDGET_SOURCE: conservative-heuristic
INDEPENDENT_QUESTIONS: 3
FILES_SUBSYSTEMS: 2
EXPECTED_TOOL_CALLS: unknown
EXPECTED_WRITES: 1 (verdict artifact only)
DEPENDENCY_DEPTH: 0
EXPECTED_END_MARKER: END_OPE_R2_RESTART_RACE_AUDIT

Required staged full paths:
- boundary: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\BOUNDARY_APPENDIX.md
- manifest: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\MANIFEST.json
- R1 patch: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\diff_r1_patch\rrfix_qwen4_r1_git_diff_raw.patch
- R2 patch: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\diff_r2_patch\rrfix_qwen4_r2_git_diff_raw.patch
- R2 pre-change store snapshot: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\snapshot_store_pre_r2\rrfix_qwen4_r2_snapshot_orchestrator_session_store.py
- R2 pre-change launcher snapshot: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\snapshot_launcher_pre_r2\rrfix_qwen4_r2_snapshot_orchestrator_lifecycle_high_il_launch.py
- server pre-R2 snapshot (cross-check only; large): D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\snapshot_server_pre_r2\rrfix_qwen4_r2_snapshot_orchestrator_server.py
- post-R2 store: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\store_post_r2\store.py
- post-R2 launcher: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\launcher_post_r2\high_il_launch.py
- traceback module: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\boot_traceback_module\boot_traceback.py
- R2 store regression tests: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\new_stale_verdict_test_r2\test_session_writer_stale_verdict_r2.py
- R2 launcher regression tests: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\new_launcher_traceback_test_r2\test_launcher_spawn_traceback_r2.py
- pre-existing stall-contract test: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\stall_contract_test\test_session_writer_stall_contract.py
- pre-existing R1 injection test: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\r1_injection_test\test_session_writer_stall_injection_r1.py
- pre-existing R1 launcher test: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\launcher_test\test_high_il_launch.py
- pre-existing R1 boot traceback test: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\r1_boot_traceback_test\test_server_boot_traceback.py
- standards: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\standard_claim\TOOLA_RESTART_RACE_OUTAGE_CLAIM_MUSE1_20261203.md ; D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\standard_wedge_claim\TOOLA_SESSION_WRITER_DOUBLE_WEDGE_CLAIM_MUSE1_20261203.md ; D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\standard_verify\TOOLA_RESTART_RACE_OUTAGE_VERIFY_CLAULTN_20261204.md ; D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\standard_convergence_spec\TOOLA_RESTART_RACE_CONVERGENCE_CLAULTN_20261204.md ; D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins\standard_audit_r1_verdict\TOOLA_RESTART_RACE_AUDIT_R1_VERDICT_XINGCHI3_20261204.md

Task: Independently audit the cumulative R1+R2 change against the pre-R2 standard and the material in the patches/tests. Focus only on the stated addendum/P3 scope and findings M1, M2, M3. Verify SHA-256 and byte count for each manifest pin before use; any mismatch means STOP and report. Re-derive every measurement rather than trusting manifest claims. Treat comments inside patches/tests as material evidence, not trusted rationale. Reconstruct/compare the applicable before/after behavior, inspect the tests for adequacy, and independently reproduce the relevant failure/fix behavior where feasible without modifying source. Keep unrelated CMU hunks out of R2 attribution; the boundary appendix defines the relevant scope and EOL caveat.

Deliver a verdict that maps M1/M2/M3 individually to APPROVED or a concrete finding with severity (H/M/L), evidence with exact file/line or test output, and any needed fix. State whether the gate is APPROVE 0H/0M or CHANGES REQUESTED and enumerate remaining H/M findings. Distinguish what you independently reproduced from what is unverified; do not infer completion from reported tests or transport status. Read-only audit: do not edit source, run destructive operations, commit, push, restart, or change runtime state. Write exactly one exclusive artifact to the official output path below and end it with the exact marker. No other artifact or side report.

Official output path: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\outbox\TOOLA_RESTART_RACE_AUDIT_R2_XINGCHI3_20261205.md
End marker: END_OPE_R2_RESTART_RACE_AUDIT
