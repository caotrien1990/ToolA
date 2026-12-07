# BLIND AUDIT R4 — restart-race (native OpenCode / GPT1)

## Verdict

**APPROVE — scoped to the restart-race addendum and cumulative R1+R2+R3+R4 findings M1, M2, M3, and P3 only. Severity: 0H / 0M / 0L.** The prior R3 M2 finding is closed by the R4 implementation and independent reproductions below. This is not a whole-repository, deployment, or literal 100% correctness claim. P1/P2/P4/P5 omissions remain outside scope; CMU server hunks are context and are not attributed.

P6 muse1 gate: **UNVERIFIED / NOT CLEARED BY THIS AUDIT.** The frozen standard_claim pin, line 103, states: `P6. Blind audit APPROVE 0H/0M + muse1 verify on disk before any commit.` This is an independent GPT1 audit, not muse1 verification. A read-only outbox name listing did not establish an applicable R4 muse1 verification; no such artifact was read or created here. This does not prove absence everywhere. Scoped technical approval is not commit authorization and does not satisfy or waive the separate gate.

## Blind exposure and boundaries

I used the frozen pre-fix standards and pins, supplied full cumulative/tracked/R3 diffs and raw test rows, current source and complete endpoint test, and the permitted prior independent R3 report/finding. I did not read R3 execution/fixer records, fixer reports, handoffs, or self-assessments. The prior report and supplied discriminator were claims/evidence to challenge, not verdict authority. No product source or endpoint test was changed; no council, staging, commit, push, restart, deletion, configuration change, or live-infrastructure operation was performed. Auditor-owned measurement scripts and this new report were written through [A]. Unrelated pre-existing dirty files are not attributed to this audit.

## Applicability, source scope, and hashes

Repository: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator

- HEAD: 4568c080a53fee5ac622a221a796d2e03182d8e7.
- Frozen R2 MANIFEST.json: 7,475 bytes, SHA256 679b15588e62051fc100ec6865a68fd6317f80a277bfb2e89952d1cf08ce6c40; BOUNDARY_APPENDIX.md: 1,321 bytes, SHA256 4b46b8b0d2fa10d4bb612402044caa71a00a6ee192a039a529202c69f87e4c00. Recomputed every frozen pin: **19/19 pass**; each of the five adopted standards (standard_claim, standard_wedge_claim, standard_verify, standard_convergence_spec, standard_audit_r1_verdict) matched its pinned byte length and SHA256.
- R3 MANIFEST.json: 7,093 bytes, SHA256 bba02211b966243274eb1f123d524a8abf7e504866ddd8630473b887bf2b7601. Manifest-matched input source hashes include the pre-R4 launcher (12,938 bytes, f9ca264ba87ca6a94601a7e72de6606de6b080838680342292e4955a53ac518f) and endpoint test (12,934 bytes, f159a021f363cf8009dbbf8d87f8a79a227b962b19c62686048b8556eb21e53a).
- Full cumulative endpoint diff: 59,523 bytes, SHA256 d525afad5ed0e074f89c594bd95669ad26f7d37f07c7b98f71826a4627d6bb80; full tracked HEAD diff: 67,395 bytes, SHA256 9c789f0d1af496152761fa4ab37649881fd60b1828548856a82a96ed98ae0415; R3 delta: 8,138 bytes, SHA256 faae2c613bf425b02ca5db05f5b357981d18d9298bf131e4c8153018a6f04c9d; RAW_TEST_AUDIT_ROWS.json: 8,122 bytes, SHA256 ce369a9ccd7d035690b82a5ab57264678e9ba92ddbf8b8f37510527cf2f2cabe. These all match the R3 manifest.
- Full cumulative endpoint diff includes nine endpoints: orchestrator/session/store.py; orchestrator/lifecycle/high_il_launch.py; orchestrator_server.py; tests/test_high_il_launch.py; and five additions: orchestrator/lifecycle/boot_traceback.py, tests/test_session_writer_stall_injection_r1.py, tests/test_server_boot_traceback.py, tests/test_session_writer_stale_verdict_r2.py, tests/test_launcher_spawn_traceback_r2.py. Full tracked HEAD diff covers the first four tracked files; R3 delta covers high_il_launch.py and test_launcher_spawn_traceback_r2.py. Server CMU hunks were context only, not attributed. The complete current untracked test endpoint was read separately (352 lines), because git diff HEAD does not include untracked content.
- Current R4 launcher: 12,875 bytes, SHA256 55f4c0900d1319b3bc881e266405b648a4fa1f0ba65b55f01dad7cd9d7555272. Current endpoint test: 14,760 bytes, SHA256 e70dc2a34118a179359533b778f050b27935d20a643cc2750f1775ab51219b87. Current `git diff HEAD -- orchestrator/lifecycle/high_il_launch.py tests/test_launcher_spawn_traceback_r2.py` returned exit 0, 7,560 bytes, SHA256 d387482a27bc00905b8c3b1076d070528b6298dd7997ebbf6a99c6bf9dfa6d7e. Git’s tracked diff omits the untracked test by design; the 352-line full test endpoint was inspected separately. In the scoped working tree, the launcher is modified and endpoint test is untracked.
- Prior independent R3 report: 14,109 bytes, SHA256 22147681c9ea0b52df4942d30c5c93f2987d61af93d8cd9ac0d721c5c42df5f5. Recomputed from its bytes and confirmed against original durable evidence record 15704f65791c4fd892ec8e2ef9db58a8. That report’s R3 finding was M2: the finally-block close error could mask the spawn exception.

Historical provenance is limited to the frozen manifests/pins, recorded raw patches, and current endpoint. Earlier raw patch history does not contain the later endpoint-test addition; that file is represented in the endpoint diff and current source. This is a provenance limitation, not a product finding. The full repository history and deployed/live behavior were not established.

## M2 — R4 closes the prior exception-masking finding

Relevant current absolute path: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\orchestrator\lifecycle\high_il_launch.py, lines 238–265. The spawn path sets spawn_failed before re-raising; diagnostic write/flush failures are caught; finally writes its terminal marker defensively; close errors are suppressed only while an original spawn exception is already propagating. On successful spawn, a close exception still propagates. This distinguishes two semantics rather than silently swallowing close failures globally.

The endpoint regression at D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\tests\test_launcher_spawn_traceback_r2.py, lines 247–297, parameterizes flush and close errors during spawn failure, asserts exact exception identity, one spawn, one close attempt, and traceback delivery through main’s fatal launcher log. It provides a useful regression guard; its injected fake verifies a close attempt, not OS-level handle release. Separate real-I/O controls below address that limit.

Independent discriminator replay (supplied script inspected and challenged; output treated as evidence, not verdict authority):

Command:

`venv312\Scripts\python.exe -B -c "import runpy; runpy.run_path(r'.orchestrator_cache\test_scripts\rr-r4-independent-m2-close-discriminator_d354fa60902f24ad.py')"`

Verbatim output:

`CASE close-ok RAISED FileNotFoundError IS_ORIGINAL True ORIGINAL_IN_CHAIN True SPAWN_CALLS 1 HANDLE_CLOSED True ORIGINAL_IN_PRIMARY True`

`CASE close-error RAISED FileNotFoundError IS_ORIGINAL True ORIGINAL_IN_CHAIN True SPAWN_CALLS 1 HANDLE_CLOSED True ORIGINAL_IN_PRIMARY True`

`CASE real-TextIOWrapper-line-buffered-raw-error RAISED FileNotFoundError IS_ORIGINAL True ORIGINAL_IN_CHAIN True SPAWN_CALLS 1 HANDLE_CLOSED True ORIGINAL_IN_PRIMARY True`

`ORIGINAL_IDENTITY_PASS 3/3; single spawn; traceback in primary launcher log`

Auditor-owned independent probe command:

`venv312\Scripts\python.exe -B -c "import runpy; runpy.run_path(r'.orchestrator_cache\test_scripts\gpt1_r4_independent_close_flush_audit.py')"`

Verbatim output:

`PASS spawn_plus_flush_and_close_error: identity/chain preserved; one spawn; one close attempt; fatal traceback logged`

`PASS spawn_plus_close_error: identity/chain preserved; one spawn; one close attempt; fatal traceback logged`

`PASS real_close_then_raise: original spawn exception preserved; wrapper/raw closed=True; one spawn/close`

`PASS success_close_error: close error propagated; wrapper/raw closed=True; one spawn/close`

`INDEPENDENT_R4_M2_CHECKS 4/4 PASS; fake close failures prove close-attempt, not OS-handle release`

This probe explicitly compares exception object identity, type, cause/context chain, exactly one spawn, exactly one close attempt, fatal traceback text in the launcher primary log, and successful-spawn close-error behavior. The close-after-real-close control confirms both wrapper and raw temporary file are closed even when close raises afterward. Independent real TextIOWrapper/raw-flush integration command:

`venv312\Scripts\python.exe -B -c "import runpy; runpy.run_path(r'.orchestrator_cache\test_scripts\gpt1_r4_real_handle_flush_failure.py')"`

Verbatim output:

`PASS real_textio_flush_error: original_identity=True spawn_calls=1 text_closed=True raw_closed=True raw_close_calls=1 raw_flush_calls=1`

Classification: **pass** for the scoped M2 close/flush identity, chain, one-spawn, close-attempt/closure, traceback/logging and success-path semantics. The real-I/O controls directly challenge the earlier R3 case; the R3 exception masking is not reproduced under R4.

## M1, M3, and P3 controls

**M1 — pass within the exercised stale/current discriminator and watchdog tests.** Current source at D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\orchestrator\session\store.py:384–412 rechecks batch sequence identity while holding the metrics lock and limits one wedge failure per batch. The real watchdog replay test at D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\tests\test_session_writer_stale_verdict_r2.py:76–147 orchestrates a stale batch-1 verdict against a batch-2 stamp collision and asserts the correct batch judges, one latch per batch, and a durable submit after completion. Frozen/current method-level control was freshly rerun:

Command: `venv312\Scripts\python.exe -B -c "import runpy; runpy.run_path(r'.orchestrator_cache\test_scripts\gpt1-r3-final-m1-frozen-source-controls_96a8158e0b247816.py')"`

Output (verbatim):

`M1 stall PRE_R2_STALE_LATCHED True R3_STALE_LATCHED False R3_CURRENT_LATCHED True`

`M1 wedge PRE_R2_STALE_LATCHED True R3_STALE_LATCHED False R3_CURRENT_LATCHED True`

`M1_DISCRIMINATORS_PASS 2/2; method-only frozen-source counterfactual; full watchdog replay separately in pytest`

Expected logger output from intentional positive controls was on stderr: `SessionWriter STALLED: independent-control` twice and `SessionWriter FAILED: independent-control` twice. No assertion failed.

**M3/P3 — pass for tested controls.** Current launcher source opens the boot log before spawn, redirects child stdout/stderr, sets startup faulthandler, and closes the handle. Endpoint tests at lines 303–330 exercise native crash before the application traceback installer runs and a negative control without the environment flag. Fresh targeted run:

`venv312\Scripts\python.exe -B -m pytest -vv -p no:cacheprovider tests/test_launcher_spawn_traceback_r2.py -k "current_traceback_not_stale_primary_controls_fallback or native_crash_before_install or negative_control_without_env"`

Verbatim result from durable raw audit row `5f0247a690db45648db0a8d77cbfe775`: `8 passed, 11 deselected in 2.39s` (8 selected; zero skipped; stderr empty). Six current-traceback routing cases and native-crash positive/negative controls passed. This is not a claim about live services or deployment-wide startup conditions.

## Validation and outcome taxonomy

Commands were rerun or their original raw durable audit rows were independently retrieved read-only. Exact commands and observed results:

1. `venv312\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_launcher_spawn_traceback_r2.py` — `19 passed in 3.19s`, stderr empty, exit 0. Classification: **pass 19**, skip 0; audit record `9b18a339dda347c3ba45a4d79dacd8d6`.
2. `venv312\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_session_writer_stall_contract.py tests/test_session_writer_stall_injection_r1.py tests/test_session_writer_stale_verdict_r2.py tests/test_launcher_spawn_traceback_r2.py tests/test_server_boot_traceback.py tests/test_high_il_launch.py` — `49 passed in 25.42s`, stderr empty, exit 0. Classification: **pass 49**, skip 0; audit record `2bc6ac6e15b44717b1a1a247828da7e4`. This overlaps other suites; do not sum as unique cases.
3. `venv312\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_session_store_writer.py tests/test_cf07_writer_scheduling.py tests/test_cf07_protocol_controls.py tests/test_browser_open_guard_a37.py tests/test_errorname_classifier_0112.py` — `129 passed, 6 subtests passed in 36.25s`, stderr empty, exit 0. Classification: **pass 129 + 6 passing subtests**, skip 0 reported; audit record `5fafe5f053674ecabd56f4bca2459088`. Not added to core totals because suites can overlap.
4. Targeted M3/P3 command above — **pass 8**, 11 deselected (not skips), 0 failed.
5. M1 source discriminators — **pass 2/2**; this is a method-level frozen-source counterfactual, not a substitute for full watchdog replay. Full watchdog tests are in core suite.
6. M2 behavioral assertions — **pass 4/4** in the auditor probe, supplied discriminator replay **pass 3/3**, and the independent real flush integration passed. The auditor probe needed a corrected import/runner invocation before those assertions ran; its execution harness is classified **tooling retry-pass**, not a first-attempt product execution or a product flake.
7. Product pytest executions: **fail 0, skip 0, retry-pass 0** in the reported runs. Auditor setup/retrieval corrections are separate **tooling retry-pass / infrastructure** outcomes, not product passes. **Untested**: live deployment, exhaustive OS/filesystem failure modes, and out-of-scope P1/P2/P4/P5 claims. No unique aggregate test count is claimed across overlapping suites.

Auditor tooling disclosures (not product defects): direct probe loading first failed with `ModuleNotFoundError: No module named 'orchestrator'`; corrected runpy execution reached the assertions. Evidence printing encountered cp1252 `UnicodeEncodeError`, corrected with ASCII-escaped output. SQL/inline and multiline quoting attempts produced `SyntaxError` (including `unterminated string literal`) or empty stdout despite return code 0; those attempts prove nothing. A wrapper returned `REDIRECTION_NOT_EFFECTIVE` despite command return code 0; original durable rows were later retrieved read-only. An aggregate client timeout was resolved by retrieving completed durable rows, not by assuming failure or blindly replaying. Finalization also rejected one JavaScript-escaped path with `INVALID_PATH_CONTROL_CHAR` before access; the corrected forward-slash path succeeded. Report read-back detected ANSI escape sequences and an inaccurate targeted duration; these report-only defects were corrected. No product assertion failure was retried into a pass.

## Final scoped determination

M1 pass; M2 pass (R3 exception-identity defect closed by R4 and real-I/O challenged); M3 pass for tested controls; P3 pass for covered controls. **APPROVE within the declared audit scope, severity 0H/0M/0L.** P6 remains pending separate muse1 verification on disk before any commit; this report does not satisfy or waive that gate.


## Evidence index and completion checks

The requested 20261205 basename is retained. Final completion checks use the provided local date December 6, 2026. Relative paths in commands resolve under the absolute repository root above.

Adopted frozen standards (all independently matched their manifest byte length and SHA256):

| Pin / file | Bytes | SHA256 |
|---|---:|---|
| standard_claim / TOOLA_RESTART_RACE_OUTAGE_CLAIM_MUSE1_20261203.md | 9521 | 9d5a55e6dd907e38ac0ca9b06caf4ec988b9876600f117fd27fb17802e081b94 |
| standard_wedge_claim / TOOLA_SESSION_WRITER_DOUBLE_WEDGE_CLAIM_MUSE1_20261203.md | 5239 | 476a881fd1ba7b2fca6bb8511813155510416bc684b5a9dd54f31818d76348f1 |
| standard_verify / TOOLA_RESTART_RACE_OUTAGE_VERIFY_CLAULTN_20261204.md | 10503 | 1ad93e2fad8575a84744f37a76d40fd672de6bdeba5637689b90cd6168e128c1 |
| standard_convergence_spec / TOOLA_RESTART_RACE_CONVERGENCE_CLAULTN_20261204.md | 9136 | d185fa60288848bc2cf0083af143bef0c6bdbdd4c160a725fbe1a250c24cc89a |
| standard_audit_r1_verdict / TOOLA_RESTART_RACE_AUDIT_R1_VERDICT_XINGCHI3_20261204.md | 5642 | 8645c94e8f2b23804d38d7581a18ac800f7b951c3d4a81931f2d6339ffb40950 |

Frozen pin directory: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\pins (one file in each pin-named subdirectory). Fresh integrity output: `PINS 19 PASS 19 FAIL 0`. R3 original hash proof is the raw read-only audit row quoted above, not an Ope execution report.

Probe source identity (directory: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.orchestrator_cache\test_scripts):

| Probe file | Bytes | SHA256 |
|---|---:|---|
| gpt1_r4_independent_close_flush_audit.py | 5273 | 1db8c286e7876877b91c64ff4e3baa6249c9c84db94c0d1c8928f0e8cd5740bb |
| gpt1_r4_real_handle_flush_failure.py | 1706 | 9bbc72fceb024e924306694e82f1df5d814736c6488d83a7bd9571d86ec27827 |
| gpt1_r4_real_textio_flush_close.py | 814 | 428a99e9a25daf52b77ac56814042bf36bd747ac5e0d497be74584c5f688a625 |
| rr-r4-independent-m2-close-discriminator_d354fa60902f24ad.py | 2217 | d354fa60902f24ad43f14293bfd6ce9911d8ac1f100349d454d0ea370028e58c |
| gpt1-r3-final-m1-frozen-source-controls_96a8158e0b247816.py | 1861 | 96a8158e0b2478160dec55bc68cd1bdbef64140f29fda8d8be11fdf474ed9beb |

Auditor M2 probe source lines 36–68 preserve pre-existing cause/context and exercise FileNotFoundError plus KeyboardInterrupt. Lines 70–107 exercise real close-then-raise and successful-spawn close-error propagation. A fake close that throws before releasing a resource proves only an attempted close; actual release is established only by the separate real-I/O controls, not asserted universally.

Post-write validation: [A] `validate` with checks `file,encoding` confirmed UTF-8 readability, valid UTF-8, no BOM and no mojibake. Markdown has no syntax checker (`checked:false`), so that is not represented as syntax validation. A separate byte-level read-back checks the final marker, absence of C0 controls except normal whitespace, and no replacement characters. Final source/test hashes and the exact 7560-byte current git diff were unchanged. Governed git_status reported 0 staged files and 0 conflicts; other repository dirty state was not changed or attributed.

Recommendation: accept the scoped technical closure of M1/M2/M3/P3, retain the source/provenance and runtime limits above, and do not treat this report as the missing muse1 verification or as permission to commit.

END_NATIVE_GPT1_R4_RESTART_RACE_AUDIT
