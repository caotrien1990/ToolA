# BLIND AUDIT R2 — restart-race (native OpenCode)

Auditor: Ope / GPT1. Scope: cumulative R1+R2, addendum/P3 and findings M1/M2/M3. P1/P2/P4/P5 omissions are not audited as defects; unrelated CMU hunks are not attributed to restart-race. I did not read fixer reports, mutant runners, scratch clones, handoff or fixer rationale. No source/test edits, restart, commit or runtime changes.

## Verdict

**CHANGES REQUESTED — APPROVE 0H/0M is not supported.**

- **M1: PASS.** Both stall/wedge latches recheck batch sequence under the metrics lock. The watchdog regression replays a stale verdict across a batch boundary with a forced stamp collision.
- **M2: PARTIAL.** Spawn failure preserves the original exception and writes to the successfully opened boot handle. However, main's fallback still fails when the primary log exists, is nonempty, but is unwritable. This is the P3 residual below, not a second independent defect.
- **M3: PASS for tested repro.** PYTHONFAULTHANDLER is enabled at interpreter startup; positive/negative controls use real pythonw and a cloned server with a native crash before handler installation.
- **P3 residual: OPEN.** main() treats primary.is_file() plus size > 0 as proof the current traceback was written. A stale nonempty locked log makes append_log() swallow OSError, suppresses fallback, and loses the current traceback. Independently reproduced.

## Integrity and applicability

BOUNDARY_APPENDIX.md: 1321 bytes, SHA256 4b46b8b0d2fa10d4bb612402044caa71a00a6ee192a039a529202c69f87e4c00. MANIFEST.json: 7475 bytes, SHA256 679b15588e62051fc100ec6865a68fd6317f80a277bfb2e89952d1cf08ce6c40. All 19/19 pins matched manifest byte counts and SHA256 before semantic use.

Independent checker:
D:/0. TRIEN/1. DATA/DATA/5. VIBE APP/1. APP/8. ToolA/project-orchestrator/.orchestrator_cache/test_scripts/rr-r2-blind-audit-integrity-independent_51d39bfaeddf8d82.py

Verbatim output (exit 0):
INPUT BOUNDARY_APPENDIX.md 1321 4b46b8b0d2fa10d4bb612402044caa71a00a6ee192a039a529202c69f87e4c00 PASS
INPUT MANIFEST.json 7475 679b15588e62051fc100ec6865a68fd6317f80a277bfb2e89952d1cf08ce6c40 PASS
PIN_INTEGRITY 19 /19 PASS
LIVE_APPLICABILITY 10/10 BYTE_IDENTICAL
OUTPUT_EXISTS False

Live bytes matched 10 relevant pins: store.py, high_il_launch.py, boot_traceback.py, orchestrator_server.py and six related regression tests. The report did not exist immediately before creation.

## Findings

### M1 — stale verdict crossing batch boundary: PASS

store.py:384-412 and :416-445 check batch_seq == self._batch_seq under _metrics_lock in _mark_failed() and _mark_stalled(). The watchdog snapshots active_since, active_seq and last_progress together at :486-509. Terminal failures without batch_seq are not blocked.

tests/test_session_writer_stale_verdict_r2.py:76-147 holds the batch-1 watchdog verdict at latch entry, ends batch 1, starts batch 2, forces a timestamp collision, resumes the old verdict and requires judged sequence 2, one log for the batch, and a successful durable submit afterwards. Lines :150-182 cover stall, wedge, no-collision sequence mismatch and terminal failure.

Independent before/after control removed the R2 sequence guard from the audited method to model R1, then applied the same stale sequence/state to both versions. Exit 0, stdout:
R1_MODELED_STALE_LATCHED True
R2_ACTUAL_STALE_LATCHED False
M1_BEFORE_AFTER_CONTROL PASS

Runner: D:/0. TRIEN/1. DATA/DATA/5. VIBE APP/1. APP/8. ToolA/project-orchestrator/.orchestrator_cache/test_scripts/rr-r2-m1-before-after-control-v4_2e198c6626d6ac3b.py

### M2 — spawn exception/fallback: PARTIAL

high_il_launch.py:236-260 initializes rc=None, writes traceback to the opened boot handle, re-raises the original exception and closes the handle safely. tests/test_launcher_spawn_traceback_r2.py:54-82 checks missing executable, original exception, fallback and exactly one spawn; :85-95 checks fail-before-spawn if neither log opens; :97-118 checks main() fallback when primary is blocked. Those tested cases pass. The fallback coverage does not test a stale nonempty locked primary; the residual keeps M2 from being fully closed.

### M3 — native crash before handler installation: PASS for repro

high_il_launch.py:195-215 redirects stdout/stderr, enables unbuffered output, and sets PYTHONFAULTHANDLER=1 before interpreter startup. test_launcher_spawn_traceback_r2.py:40-48 injects faulthandler._sigsegv() before the handler in a clone; :124-152 uses real pythonw and requires Fatal Python error plus the injected file/line, with a negative control when the environment variable is absent. Lines :154-173 check pythonw, redirection, CREATE_NO_WINDOW and absence of DETACHED/BREAKAWAY.

### P3 — stale primary suppresses fallback: OPEN, reproduced

high_il_launch.py:109-115 swallows OSError in append_log(). main():323-329 calls append_log(primary, text), then treats file existence and size > 0 as success. It does not prove the current text was written. When a stale primary is nonempty but unwritable, the fallback loop :331-338 is skipped.

Independent Windows lock control (CreateFileW, no sharing) with a traceback sentinel; exit 0, stdout:
P3_CASE {'case': 'stale_nonempty_locked', 'primary_size': 5, 'sentinel_in_primary': False, 'fallback_exists': False, 'sentinel_in_fallback': False}
P3_CASE {'case': 'empty_locked', 'primary_size': 0, 'sentinel_in_primary': False, 'fallback_exists': True, 'sentinel_in_fallback': True}
P3_CASE {'case': 'stale_nonempty_writable', 'primary_size': 645, 'sentinel_in_primary': True, 'fallback_exists': False, 'sentinel_in_fallback': False}
P3_STALE_PRIMARY_FALLBACK_BUG_REPRODUCED

Runner: D:/0. TRIEN/1. DATA/DATA/5. VIBE APP/1. APP/8. ToolA/project-orchestrator/.orchestrator_cache/test_scripts/rr-r2-audit-p3-stale-primary-lock_19f8a6350956df86.py
Stdout SHA256: 0f196971522da5ef33a874437e5f6ecc9a61f6848209d0a73fcc7243ff9f150a

Additional control separated fallback filenames from the primary launcher log: primary existed/nonempty, writable=False, expected boot fallback=False, expected external fallback=False. This rules out accidentally using the primary path as the fallback.

## Validation

Command executed through the project runner:
python.exe -B -m pytest -q -p no:cacheprovider tests/test_session_writer_stall_contract.py tests/test_session_writer_stall_injection_r1.py tests/test_session_writer_stale_verdict_r2.py tests/test_launcher_spawn_traceback_r2.py tests/test_server_boot_traceback.py tests/test_high_il_launch.py

Verbatim result: 36 passed in 18.63s; exit 0; stderr empty. Tool stdout SHA256 96ceee3bce46c2dd92ec84b8a40c4f3e4783020d23eb850c5497c6e2b983b6d4. Runner: D:/0. TRIEN/1. DATA/DATA/5. VIBE APP/1. APP/8. ToolA/project-orchestrator/.orchestrator_cache/test_scripts/rr-r2-independent-core-validation_38e2ffbb2c3a95c7.py

Adjacent regression: 129 passed, 6 subtests passed, 17.44s, exit 0. Regression passes do not close the P3 residual.

## Provenance and limitations

Read the appendix and verified all 19 pinned hashes/byte counts; relevant live source/tests are byte-identical. Compared cumulative R1/R2 against pinned patches, snapshots and standards. R2 patch targets store.py and high_il_launch.py; the server snapshot was not changed by R2. Unrelated CMU hunks are excluded from attribution. No live daemon/network end-to-end, CI/deploy, every native-crash mode, or every filesystem failure was verified; daemon was not restarted. Earlier failed probes were not used as evidence.

The M1 before/after control models R1 by removing the guard from the audited method; primary evidence remains the R2 watchdog replay and observed R2 behavior. Conclusions are limited to stated tests and repros.

## Recommendation

Do not approve 0H/0M while P3 fallback remains open. Replace the landed check with proof that the current write succeeded (or directly use the write result/handle); continue to fallback if success cannot be verified. Add a regression for an existing nonempty locked primary, a distinct fallback path, and sentinel negative/positive controls. Re-run the suite and request a fresh blind audit after correction. No restart/commit/push in this audit.

## Completion — independent audit evidence (2026-12-05)

Append-only completion: original 8183 bytes, SHA256 d1ca12fb93b4b57e14b8fc9bbd3c2804ef527488fab59bd91fbc38a622e2c7dc. Original lines 1-86 are retained. No fixer rationale, council, source/test/config edit, daemon restart, commit or push was used. Only this report is amended.

### 1. Severity and gate

**P3 residual: MEDIUM. Remaining confirmed findings within the audited addendum/P3 scope: 0 HIGH / 1 MEDIUM / 0 LOW. CHANGES REQUESTED; APPROVE 0H/0M gate FAILS.** M2 partial and P3 residual are ONE defect, not two; M1/M3 retain their tested-scope dispositions. Reconstruction unknowns below are audit gaps, not invented additional product findings.

Adopted pre-R2 standard_convergence_spec:12, :22 (A4), :33 requires recoverable launcher/daemon traceback and fallback diagnostic logging. standard_audit_r1_verdict:15-18 identifies lost launcher traceback on fallback as a MEDIUM acceptance failure. Independently, high_il_launch.py:109-115 swallows OSError and :323-329 tests stale existence/size, skipping :331-338. The original raw Windows-lock repro at report:57-64 (exit 0) measures: stale_nonempty_locked => primary_size=5, sentinel_in_primary=False, fallback_exists=False, sentinel_in_fallback=False; empty_locked => fallback_exists=True/sentinel_in_fallback=True; stale_nonempty_writable => sentinel_in_primary=True. The distinct-fallback control at report:66 also returned PRIMARY_WRITABLE False, EXPECTED_BOOT_FALLBACK_CREATED False, EXPECTED_EXTERNAL_FALLBACK_CREATED False; stdout SHA256 b3f9fd5b092b736d4b46a7832a2c428755f7574c2aa385e2f29a37a05b92e877. Thus an available alternate path is bypassed and the CURRENT fatal traceback is lost: material diagnostic/recovery failure, not cosmetic. These measurements do not establish data loss, security compromise or a broader availability impact warranting HIGH.

### 2. Reconstruction: correction, actual command and equality

Correction to report:79: prior "Compared cumulative R1/R2" meant semantic source/hunk/standard review plus live-to-pin checks, NOT byte-complete reconstruction. No earlier full-chain command/equality proof is claimed.

New independent R2 check reconstructs both complete files in memory from verified pre-R2 snapshots and all five diff_r2_patch hunks: validate original/output line positions, every context/deleted line, hunk counts and exactly two target files; copy untouched bytes and encode additions using measured snapshot CRLF. Compare FULL reconstructed byte strings to post-R2 pins AND live files. No fuzzy matching, omitted hunks, post-result normalization or fixture/source writes. It is not git apply AS-IS. The server is separately raw-byte-equal to its unchanged snapshot.

All commands below ran with cwd D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator. Own evidence database: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.orchestrator_cache\durable_audit.db (read-only URI mode=ro); table durable_audit_outbox. Reconstruction source is the 2581-byte Python payload in own audit row cd59c84fb9fb436ba56622bdca6aa9ad, JSON body.command, decoded source SHA256 3435821b2c15dca858154f9419e3a6046cf1c2c35de9fbd224da320c9886d685. Exact original command UTF-8 SHA256 d0b402ad666be36bc403ef43aaf0d8d431a1a1696a75dd81e8965b4f2b344d0c; payload_json UTF-8 SHA256 9b4a8801b004addf4398c99d364f2b318bb07a5a4abee7461ac37f7cfa7bccb9. Exact read-only replay command ACTUALLY executed in this completion, exit 0, stderr empty, timed_out=False:
~~~text
"venv312/Scripts/python.exe" -B -c "import base64,hashlib,json,pathlib,sqlite3; c=sqlite3.connect(pathlib.Path('.orchestrator_cache/durable_audit.db').resolve().as_uri()+'?mode=ro',uri=True); a=json.loads(c.execute('select payload_json from durable_audit_outbox where audit_id=?',('cd59c84fb9fb436ba56622bdca6aa9ad',)).fetchone()[0]); c.close(); s=base64.b64decode(a['body']['command'].split('b64decode(')[1].split(chr(39))[1]); assert hashlib.sha256(s).hexdigest()=='3435821b2c15dca858154f9419e3a6046cf1c2c35de9fbd224da320c9886d685'; exec(s)"
~~~
Raw output:
~~~text
R2_REBUILD orchestrator/session/store.py HUNKS 2 BYTES 131009 SHA256 56ad6df198de8396567da4cac865221af8321193435c10ad17ae8d380ecad6c0 RAW_BYTE_EQUAL True LIVE_EQUAL True SNAPSHOT_EOL b'\r\n'
R2_REBUILD orchestrator/lifecycle/high_il_launch.py HUNKS 3 BYTES 13370 SHA256 a83b45caff78dc83fb4f144b1868a3c8b91c44de53ebe29421e8c46eb1820081 RAW_BYTE_EQUAL True LIVE_EQUAL True SNAPSHOT_EOL b'\r\n'
R2_PATCH_FILES 2 HUNKS 5 ALL_CONTEXTS_MATCH True
R2_SERVER_UNCHANGED_RAW_BYTE_EQUAL True
R2_FULL_FILE_RECONSTRUCTION PASS (in-memory, snapshot EOL; not git apply)
CUMULATIVE_R1_PLUS_R2_RECONSTRUCTION NOT_VERIFIED
~~~
**Full pre-R1 -> R1 -> R2 cumulative reconstruction: NOT VERIFIED.** No complete original-baseline/archive chain was rebuilt. The allowed pack has pre-R2 snapshots, not pinned pre-R1 file snapshots. R2 equality is not proof of cumulative patch applicability/provenance back to pre-R1; the original full-chain acceptance remains incomplete. No prior auditor/manifest reconstruction assertion is substituted for independent proof. Unrelated server CMU hunks remain outside attribution.

### 3. Exact adjacent regression selection and recovered raw result

Independently read runner (line 2): D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.orchestrator_cache\test_scripts\rr-r2-final-adjacent-regression_539d08bdea41bca8.py — measured 459 bytes, SHA256 539d08bdea41bca888c11347edf806ff535c917e3050285dad4c231dd7298f23. It invokes sys.executable, captures stdout/stderr and prints/exits with pytest's return code. Exact resolved test selection:
~~~text
"D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\venv312\Scripts\python.exe" -B -m pytest -q -p no:cacheprovider tests/test_session_store_writer.py tests/test_cf07_writer_scheduling.py tests/test_cf07_protocol_controls.py tests/test_browser_open_guard_a37.py tests/test_errorname_classifier_0112.py
~~~
Original 17.44s aggregate at report:75 is retained; its full old raw output was not recovered (prior recorded stdout SHA256 ab28303e719cedcb8c3bb9ec0e2e938bcfd88891712c763c24784d4c6acbc9e0). Do not mislabel the fresh run as that old output. The SAME unchanged runner/selection was freshly executed using this exact child command:
~~~text
"D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\venv312\Scripts\python.exe" -B .orchestrator_cache/test_scripts/rr-r2-final-adjacent-regression_539d08bdea41bca8.py
~~~
Fresh raw child stdout:
~~~text
.................................................................. [ 51%]
...............................................................          [100%]
129 passed, 6 subtests passed in 27.40s
ADJACENT_EXIT 0
~~~
Captured stdout 214 bytes, SHA256 0d1f30de1a9d7e366cd11d7598ac2e6dd69c5e7591acdbb9b139b3240b637e11; stderr 0 bytes, SHA256 e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855; RUNNER_EXIT 0. Pass is based on pytest output AND exit, not exit alone. The client fetch timed out; the process was NOT blindly rerun. Its completed output was recovered from ONLY own durable_audit_outbox row 7ae5ad7a0bcb46e8965990df36ce5f22, result.stdout, payload_json UTF-8 SHA256 840d6940bd28ea88d85908beb2cc897f65d4d55dedf281e35f8c26167cd5a869. No separate output file was created; this database row is the raw evidence artifact. Regression pass does not close P3.

### 4. Per-pin integrity: freshly measured bytes and SHA256

Independent read-only Python checker: read_bytes(), len(), hashlib.sha256(), assert both against manifest for EACH pin; exit 0, stderr empty, timed_out=False. All 19 measured results are below (a prior output-encoding-only attempt failed with UnicodeEncodeError; JSON ensure_ascii=True retry succeeded, not a product failure). No manifest assertion alone is treated as a measurement.
~~~text
PIN standard_claim 9521 9d5a55e6dd907e38ac0ca9b06caf4ec988b9876600f117fd27fb17802e081b94 PASS
PIN standard_wedge_claim 5239 476a881fd1ba7b2fca6bb8511813155510416bc684b5a9dd54f31818d76348f1 PASS
PIN standard_verify 10503 1ad93e2fad8575a84744f37a76d40fd672de6bdeba5637689b90cd6168e128c1 PASS
PIN standard_convergence_spec 9136 d185fa60288848bc2cf0083af143bef0c6bdbdd4c160a725fbe1a250c24cc89a PASS
PIN standard_audit_r1_verdict 5642 8645c94e8f2b23804d38d7581a18ac800f7b951c3d4a81931f2d6339ffb40950 PASS
PIN diff_r1_patch 14956 b3cb784ec4c1ccb22b7a4ed13102a2a54d21b538d6a57dbfcdf0c54dff753271 PASS
PIN diff_r2_patch 5608 84c99cca66c371b1b6daff76faf3f4d403fc4a5ac9327fffee807e11d3684fae PASS
PIN snapshot_store_pre_r2 130182 7b8a0cccc7b1103e56f0000372786bed58700239513d0928231904b15ac054d1 PASS
PIN snapshot_launcher_pre_r2 11392 2cd0dc3c574591e629f19391af31214b3fef5f683ca35e6bcf797b8c906c7bfd PASS
PIN snapshot_server_pre_r2 1116462 264086dc88c57d42e40fadfcce419e5e93ae29e791fd37d4e19372313b2f87f0 PASS
PIN new_stale_verdict_test_r2 8078 72c7b406a97141da87ca6aff35b3a40f7c696245f68144aa18cb2ef7020d0f92 PASS
PIN new_launcher_traceback_test_r2 7335 c492114d487786e67483444756a953ec9e1654b0892cb9c4a70d9a513123fac6 PASS
PIN store_post_r2 131009 56ad6df198de8396567da4cac865221af8321193435c10ad17ae8d380ecad6c0 PASS
PIN launcher_post_r2 13370 a83b45caff78dc83fb4f144b1868a3c8b91c44de53ebe29421e8c46eb1820081 PASS
PIN boot_traceback_module 3504 065a5d304f7f53893d7693256b75bb517cd2f902dc5ebf030d41a8bf483f773e PASS
PIN stall_contract_test 13375 c9e5db43a955ce20375bee4eb8e660173751ec599610d74da370751c0e05734e PASS
PIN r1_injection_test 9302 7990bf9ae14490bc9a03dd2ea154b6ba165b6f938d89ceeedc57357c92aed243 PASS
PIN r1_boot_traceback_test 4324 f2c236028acddc3d44057d8a44f0ebf46ef4e5fa8c752078c99a84662d3741e4 PASS
PIN launcher_test 5858 72d70749c16c76bf96ae30121624ae08e7e08c6d0155ef3c1bf50b848faa1435 PASS
PIN_INTEGRITY 19/19 PASS
~~~
Mapping: D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator\.council\tmp_rr_r2_audit_20261205_ope\DATA\MANIFEST.json, pins_in_place; each measured staged file is DATA\pins\<key>\<Windows basename of manifest path>. Appendix/manifest adopted digests remain as at report:16.

Recommendation: do not approve/commit/deploy; correct the single MEDIUM fallback defect and complete cumulative reconstruction, then obtain fresh independent approval. This completion does not change source or runtime.

END_NATIVE_OPE_R2_RESTART_RACE_AUDIT
