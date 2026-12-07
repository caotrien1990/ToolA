# BLIND AUDIT R3 — restart-race (native OpenCode)

Auditor: Ope / GPT1. Fresh independent audit. Scope: restart-race addendum and P3 cumulative R1+R2+R3, plus prior findings M1/M2/M3. P1/P2/P4/P5 omissions are not findings in this audit. Existing server CMU hunks are context only and are not attributed to restart-race.

## Blind declaration and boundaries

I had not participated in implementation. Inputs were the supplied full diffs, raw measurements, frozen pre-fix standards/pins, the explicitly allowed pre-R3 independent R2 audit for historical locators, and my own read-only source/test measurements. I did not use R3 fixer rationale, fixer handoff, fixer self-assessment, harness/design-seat artifacts, or scratch-clone reports as authority. No implementation/source/test files were edited; isolated tests and subprocess measurements were run. No runtime/configuration changes, staging, commit, restart, delete, or live-daemon control was performed. This report and the auditor-owned measurement scripts used for the audit were the only created artifacts.

## Verdict

**CHANGES REQUESTED — APPROVE 0H/0M is not supported.**

Severity count: **0H / 1M / 0L**.

- **M1: PASS.** Batch-sequence identity rechecks reject stale watchdog verdicts for both STALLED and wedge FAILED paths, while current-sequence positive controls still latch.
- **M2: PARTIAL — one Medium residual remains.** Spawn traceback writing and fallback routing are materially corrected, but launch_server still has an unguarded handle.close() in its finally block. If close raises while subprocess.run() has already raised the original spawn exception, the close exception replaces the outward exception identity. The original remains in the exception chain and primary log in measured cases, but this does not satisfy the frozen M2 requirement to preserve the original exception.
- **M3: PASS for the tested repro.** Startup PYTHONFAULTHANDLER=1 produces the native-crash stack before the Python boot handler is installed; the negative control without the environment flag does not produce the fatal stack.
- **P3: PASS for covered controls.** The launcher opens a per-boot diagnostic file before spawn, redirects stdout/stderr, uses fallback locations, and refuses to spawn when no diagnostic location is available. The tested launcher exception path routes a current traceback rather than trusting stale primary-file metadata.

The remaining M2 issue must be returned to the parent for another fresh fix/audit loop. I did not repair it.

## Input integrity and applicability

Authoritative frozen standards were the R2 pin set, not mutable original paths. Independent checks reported:

- R2_FROZEN_PINS_OK 19 BAD []
- R3_INPUTS_OK 21 BAD []
- Live HEAD: 4568c080a53fee5ac622a221a796d2e03182d8e7
- FULL_CUMULATIVE_ENDPOINT.diff: 59,523 bytes, SHA256 d525afad5ed0e074f89c594bd95669ad26f7d37f07c7b98f71826a4627d6bb80, manifest match.
- FULL_GIT_HEAD_TRACKED.diff: 67,395 bytes, SHA256 9c789f0d1af496152761fa4ab37649881fd60b1828548856a82a96ed98ae0415, manifest match.
- FULL_R3_DELTA.diff: 8,138 bytes, SHA256 faae2c613bf425b02ca5db05f5b357981d18d9298bf131e4c8153018a6f04c9d, manifest match.
- RAW_TEST_AUDIT_ROWS.json: 8,122 bytes, SHA256 ce369a9ccd7d035690b82a5ab57264678e9ba92ddbf8b8f37510527cf2f2cabe, manifest match.

The cumulative endpoint diff covers tracked endpoint changes from exact pre-R1 snapshots plus new R1/R2/R3 files. The complete HEAD diff was retained untrimmed for context. Historical raw-patch reconstruction was independently checked: 19/19 patch hunks matched, three source chains rebuilt byte-exactly, and the separate launcher-test endpoint addition was correctly identified as absent from old raw patches but present in the supplied endpoint diff. This is a provenance limitation, not a product finding.

## Finding M2 — boot-handle close can mask the original spawn exception

### Applicable standard

The frozen R1 verdict requires that a spawn error keep the original exception and that its traceback remain recoverable through the opened diagnostic handle/path. The frozen convergence A4/P3 requirement likewise requires recoverable launcher and daemon traceback behavior. R3 correctly initializes rc, writes the spawn traceback, and reports append success based on current write and close. However, the launcher's own boot-handle close is outside an exception-preserving guard.

### Source evidence

Absolute source path:
D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\orchestrator\lifecycle\high_il_launch.py

- Lines 238-252: rc = None; subprocess.run(**kwargs) is wrapped; except BaseException writes [launcher-spawn-error] and re-raises.
- Lines 253-262: finally writes the end marker, catches only OSError from that write/flush, then calls unguarded handle.close() at line 261 before returning rc.
- Lines 109-117: append_log() now returns false when the current write or context-manager close fails, correctly driving main-level fallback selection. This does not protect the distinct boot handle in launch_server().

### Independent discriminator

Command run from project root through run_project_command:

`.\venv312\Scripts\python.exe -B -c "import runpy; runpy.run_path(r'.orchestrator_cache\test_scripts\gpt1-r3-final-m2-close-discriminator_2c927213ccdfa441.py')"`

Verbatim decisive output:

`CASE close-ok RAISED FileNotFoundError IS_ORIGINAL True ORIGINAL_IN_CHAIN True SPAWN_CALLS 1 HANDLE_CLOSED True ORIGINAL_IN_PRIMARY True`

`CASE close-error RAISED OSError IS_ORIGINAL False ORIGINAL_IN_CHAIN True SPAWN_CALLS 1 HANDLE_CLOSED True ORIGINAL_IN_PRIMARY True`

`CASE real-TextIOWrapper-line-buffered-raw-error RAISED OSError IS_ORIGINAL False ORIGINAL_IN_CHAIN True SPAWN_CALLS 1 HANDLE_CLOSED True ORIGINAL_IN_PRIMARY True`

`CHAIN OSError:RAW_DISK_WRITE_SENTINEL -> OSError:RAW_DISK_WRITE_SENTINEL -> FileNotFoundError:[Errno 2] SPAWN_SENTINEL`

`MEASUREMENT_PASS 3/3; ORIGINAL_IDENTITY_CONTRACT_FAIL 2/3; no retry; original traceback retained`

This direct product-behavior discriminator proves:

1. Exactly one spawn attempt occurs.
2. The original spawn exception is preserved when close succeeds.
3. A close failure changes the raised exception type/identity in both a controlled close-error case and a real line-buffered TextIOWrapper write/close-error case.
4. The original exception remains discoverable in the chain and its traceback text remains in the primary log in these cases.

Point 4 is insufficient for the standard: callers receive the close exception, not the original spawn exception. A supervisor or diagnostic consumer branching on raised exception type/identity can observe the wrong failure. This is Medium because it affects launcher failure semantics and observability, while measured traceback remains recoverable and no duplicate spawn was observed. It is not High based on supplied controls.

### Required audit disposition

**M2: FAIL / CHANGES REQUESTED, 1M.** The next loop must preserve original spawn exception identity across boot-handle close/flush failure while retaining single-spawn and traceback/fallback invariants. No implementation change was made by this auditor.

## Independent M1 controls

### Source control

The cumulative diff shows _batch_seq incremented once after connection setup, watchdog snapshots active_since, active_seq, and last_progress together under _metrics_lock, and both _mark_stalled() and _mark_failed() reject a supplied sequence that differs from the current sequence. Judged bits reset only by _clear_stalled() at batch end; _record_progress() still clears active reasons without clearing judged history.

### Frozen/current discriminator

Command:

`.\venv312\Scripts\python.exe -B -c "import runpy; runpy.run_path(r'.orchestrator_cache\test_scripts\gpt1-r3-final-m1-frozen-source-controls_96a8158e0b247816.py')"`

Output:

`M1 stall PRE_R2_STALE_LATCHED True R3_STALE_LATCHED False R3_CURRENT_LATCHED True`

`M1 wedge PRE_R2_STALE_LATCHED True R3_STALE_LATCHED False R3_CURRENT_LATCHED True`

`M1_DISCRIMINATORS_PASS 2/2; method-only frozen-source counterfactual; full watchdog replay separately in pytest`

Classification: pass for source-level stale/current discriminators. Full watchdog replay is covered by selected stale-verdict tests in the core suite below. Stderr logger lines were expected output from intentional positive controls, not a test failure.

## Independent M3/P3 controls

Command:

`.\venv312\Scripts\python.exe -B -c "import runpy; runpy.run_path(r'.orchestrator_cache\test_scripts\gpt1-r3-final-p3-m3-controls_5f2ceea7e74110e9.py')"`

Verbatim selected-run result:

`collected 17 items / 9 deselected / 8 selected`

`8 passed, 9 deselected in 1.66s`

`STDERR ''`

`CHILD_EXIT 0`

The eight selected tests passed: six Windows primary-lock/current-traceback controls, the real startup native-crash positive control, and the no-environment negative control. No selected test was skipped. This targeted command did not select the separate environment/windowless pin test; that pin is included in the 47-test core run.

Source locations:

- high_il_launch.py:197-240: pre-spawn boot-log opening, stdout/stderr redirection, unbuffered output, and interpreter-startup faulthandler environment.
- high_il_launch.py:170-188: primary/fallback candidate opening and fail-before-spawn result.
- boot_traceback.py:465-517: child-side file, faulthandler, excepthook, and traceback forwarding.
- orchestrator_server.py:60-72: early traceback installation before heavy local imports.

Classification: pass for tested P3/M3 conditions, without a live-deployment correctness claim.

## Regression and validation evidence

1. Core scoped suite:

`.\venv312\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_session_writer_stall_contract.py tests/test_session_writer_stall_injection_r1.py tests/test_session_writer_stale_verdict_r2.py tests/test_launcher_spawn_traceback_r2.py tests/test_server_boot_traceback.py tests/test_high_il_launch.py`

Verbatim result:

`...............................................                          [100%]`

`47 passed in 17.71s`

Exit code 0; stderr empty; timed_out false. Classification: pass. This includes stale-verdict watchdog replay, R1 injection controls, launcher M2/M3 tests, server boot traceback tests, and launcher structural tests. Passing tests do not negate the independent M2 close-identity discriminator.

2. Adjacent regression:

`.\venv312\Scripts\python.exe -B .orchestrator_cache\test_scripts\gpt1-r3-adjacent-regression_3fd2d7b1e1aa6c78.py`

Verbatim result:

`129 passed, 6 subtests passed in 19.27s`

`STDERR_BEGIN`

`STDERR_END`

`CHILD_EXIT 0`

Classification: pass; no retry and no skip reported.

3. Provenance/equality command:

`.\venv312\Scripts\python.exe -B -c "import runpy; runpy.run_path(r'.orchestrator_cache\test_scripts\gpt1-r3-chain-replay-git-equality_7e80da6df85c3ead.py')"`

Key output:

`SOURCE_CHAIN_SCOPED 3/3 PASS; PATCH_HUNKS 19/19 PASS; RAW_CONTEXT_BYTES EXACT; NO_EOL_NORMALIZATION`

`FULL_REPO_HISTORY NOT_VERIFIED; NO_LIVE_SOURCE_READ; NO_PROJECT_CODE_EXECUTED; NO_REBUILT_FILE_WRITTEN`

`GIT_DIFF_RC 0 RAW_EQUAL True`

Classification: pass for scoped endpoint/source-chain equality; untested for complete repository history and live deployment. The historical patch set does not contain the later launcher-test change; the supplied full endpoint diff does, and manifest integrity passed. This is not treated as a defect.

4. Final pack-integrity command:

`.\venv312\Scripts\python.exe -B .orchestrator_cache\test_scripts\gpt1-r3-final-pack-integrity_b4c871dfdde34c88.py`

Verbatim result:

`R3_INPUTS_OK 21 BAD []`

`R3_OUTPUT FULL_CUMULATIVE_ENDPOINT.diff BYTES 59523 SHA256 d525afad5ed0e074f89c594bd95669ad26f7d37f07c7b98f71826a4627d6bb80 MATCH True`

`R3_OUTPUT FULL_GIT_HEAD_TRACKED.diff BYTES 67395 SHA256 9c789f0d1af496152761fa4ab37649881fd60b1828548856a82a96ed98ae0415 MATCH True`

`R3_OUTPUT FULL_R3_DELTA.diff BYTES 8138 SHA256 faae2c613bf425b02ca5db05f5b357981d18d9298bf131e4c8153018a6f04c9d MATCH True`

`R3_OUTPUT RAW_TEST_AUDIT_ROWS.json BYTES 8122 SHA256 ce369a9ccd7d035690b82a5ab57264678e9ba92ddbf8b8f37510527cf2f2cabe MATCH True`

`R2_FROZEN_PINS_OK 19 BAD []`

Classification: pass.

## Repository state and prohibited actions

Last independent state check:

- HEAD 4568c080a53fee5ac622a221a796d2e03182d8e7
- branch main
- changed 59, staged 0, unstaged 37, untracked 22, conflicts 0
- no commit, stage, push, restart, delete, configuration change, or live-daemon control performed by this audit
- required report was absent immediately before creation

The repository was already dirty; this audit does not attribute unrelated existing changes. No source or test files were edited.

## P6 status

**P6: NOT SATISFIED.** The frozen condition is literal: blind audit APPROVE 0H/0M plus independent muse1 verification before commit. This audit is CHANGES REQUESTED with 0H/1M/0L, and muse1 verification is not evidenced here. Therefore no commit/deploy approval follows from this report.

## Remaining risks and unknowns

- Complete repository history reconstruction was not verified; only supplied scoped endpoint/source chain was checked.
- Live daemon, scheduled-task deployment, CI, and production restart behavior were not exercised; the task forbids live restart/control.
- P5 remains outside this audit's findings and is not inferred from these tests.
- M2 close-error behavior is directly measured in isolated code paths; exact OS/storage frequency of a boot-handle close error is not measured. Contract failure is deterministic when it occurs.
- No claim of literal 100% correctness is made.

## Recommendation

Return M2 to the parent for a fresh fix loop focused narrowly on preserving original spawn exception identity across boot-handle close/flush failure. Re-run the close-error discriminator, the full 47-test scoped suite, P3/M3 real-child controls, and adjacent regression. A future blind auditor may approve only after the discriminator reports original identity in close-error cases and the frozen P6 gate is otherwise met.
