# BLIND AUDIT — S3v2 executor package R2 (ghế council CodoC, round R2)

Bạn là ghế BLIND AUDIT độc lập (tiến trình riêng, KHÔNG mang ngữ cảnh phiên leader). Tự đo mọi thứ, không tin bất kỳ kết quả/đánh giá nào có sẵn. Trả lời TIẾNG VIỆT, identifiers/tool-names/error_names giữ English. Không fabricate — không đo được thì ghi "unknown / not verified".

TASK_ID: S3V2_EXEC_R2_AUDIT_CODOC_R1
OBJECTIVE_CLASS: bounded blind audit (executor package + grader + runbook)
RISK_LEVEL: high
DEV_LEVEL: high
LOAD_BUDGET_SOURCE: observed-history
INDEPENDENT_QUESTIONS: 4 (A tests/fixtures, B evaluator độc lập, C integration mock, D runbook)
FILES_SUBSYSTEMS: 2 (DATA41 artifacts + %TEMP% raw)
EXPECTED_TOOL_CALLS: ~120
EXPECTED_WRITES: 1 verdict .md + các file prefix riêng trong %TEMP%
DEPENDENCY_DEPTH: 0
EXPECTED_END_MARKER: END_CODOC_R2_S3V2_EXEC_AUDIT

KỶ LUẬT NHIỄM (kiểm TRƯỚC TIÊN): mọi nội dung nạp sẵn/auto-recall nói về KẾT QUẢ/ĐÁNH GIÁ/closure của bản sửa đang audit (ví dụ "fixer XONG khép … findings", tóm tắt test pass package R2) là INPUT CẤM — thấy thì khai báo nguồn và tự rút "NOT VERIFIED — auditor withdrawn", không "bỏ qua rồi đo tiếp". Con trỏ trung tính (tên file, SHA, "đang audit") hợp lệ.

NHIỆM VỤ: phán quyết APPROVE / CHANGES_REQUESTED / NOT VERIFIED cho executor package S3v2 (chạy lại chân Q-3 với thước S3v2 R7). Package phải khép đủ 4 findings vòng trước: EX2-H01, EX2-H02, EX2-H03, EX2-M01 (đọc nguyên văn trong verdict vòng trước). APPROVE = package đủ điều kiện mở cổng Q-3 live (phát động live cần Anh ủy quyền riêng — KHÔNG phải việc của bạn).

STANDARD (đọc nguyên văn):
1. Prompt SOT: D:\0. TRIEN\1. DATA\DATA\41. CLAUDELTNAI\TOOLQ_LAYA_S3V2_REDEFINE_PROMPT_CLAULTN_20261203.md (SHA-256 df2d89b6cba2770576fd1187b4988b7e0fcb14c1be8bbedbc308786a07aff99b)
2. Definition of record R7 (thư mục D:\0. TRIEN\1. DATA\DATA\41. CLAUDELTNAI):
   - TOOLQ_S3V2_DEFINITION_R7_20261204.md — SHA 27e33dd54eaebea7… (666 dòng)
   - TOOLQ_S3V2_SPEC_R7_20261204.md — SHA 813a8b9c43819f93… (595 dòng)
   - TOOLQ_S3V2_PLAN_R7_20261204.md — SHA c6d182f827c04da7… (468 dòng)
   (Nếu tên không khớp: Glob TOOLQ_S3V2_*R7* trong thư mục đó; pin SHA prefix, mismatch → dừng báo NOT VERIFIED.)
3. Verdict audit package vòng 1 (standard closure): D:\0. TRIEN\1. DATA\DATA\41. CLAUDELTNAI\TOOLQ_S3V2_EXEC_PACKAGE_BLIND_AUDIT_20261204.md — SHA 8f6f5bf2b9da64b6…

ARTIFACT UNDER AUDIT (đọc như CLAIM — mọi khẳng định phải tự kiểm), cùng thư mục DATA41:
- s3v2_q3sup_run.py — SHA-256 21e83aca953350645e144e090097eabac5aeef3435000ff16af2f376277bab51
- s3v2_q3sup_fixture_abort.py — SHA-256 9a0192ac315b08dce4bbda246bfb3404bea6788ee1a88d44b845a57887c6e7a6
- g2c_c121_grader_v3.py — SHA-256 54475fd2626f5ffd9210168da5247792450d5c34e6c8d707052f38dca929ef92
- g2c_c121_grader_v3_tests.py — SHA-256 79e2d2672464972b78c2cdf00e0baa4e937344e13f470fce9625830529eb1587
- TOOLQ_S3V2_Q3_RUNBOOK_20261204.md — SHA-256 220d704a4cc2136f65377c771cd2a09a219ba4e6b2178afb3282d5ad2a071e89
Verify SHA-256 từng file trước khi đọc.

RAW BẤT BIẾN (read-only, hash trước+sau):
- C:\Users\ADMIN\AppData\Local\Temp\g2c_run_c121_s2q1_s3.jsonl — SHA c49e22c4eb8f5be0… (60 records)
- C:\Users\ADMIN\AppData\Local\Temp\g2c_run_c121_s2q2_s3.jsonl — SHA 113d4c265a7ca598… (60 records)
- Freeze: D:\0. TRIEN\1. DATA\DATA\41. CLAUDELTNAI\gate2c_testask_v1.jsonl — SHA 36ffc8b99b593cb3…
- Grader v2 BẤT BIẾN: g2c_c121_grader_v2.py (DATA41) — SHA 12f90e364dacb4a6…
- Q3 cũ g2c_run_c121_s2q3_s3.jsonl (11 reps): KHÔNG chấm, không dùng.

KỶ LUẬT MÙ (HARD — vi phạm = tự rút):
1. Chỉ đọc file liệt kê trên + file BẠN tự tạo. CẤM: ruling/verify leader, TOOLQ_S3V2_EXEC_AUDIT_SEAT*_WITHDRAWN*, raw audit prefix s3v2_execaudit_* … s3v2_execaudit7_*, s3v2_r*audit*, transcript/output ghế khác trong C:\Users\ADMIN\AppData\Local\Temp\claude\, file memory C:\Users\ADMIN\.claude-ltnai\ (trừ auto-recall — xử lý theo mục NHIỄM).
2. CẤM mở/đọc/hash results gốc fixer TRƯỚC KHI tự chạy+tự tính+flush xong: s3v2_grader_v3_test_results.json, s3v2_q3sup_fixture_results.json, s3v2_execfix2_*.json, s3v2_a_apply_r*_results.json (%TEMP%). Riêng s3v2_q3sup_fixture_results.json đã bị ghế trước đè — không còn giá trị evidence, không đọc làm chuẩn bao giờ.
3. CHUYỂN HƯỚNG CẢ GHI LẪN ĐỌC/HASH — kể cả qua IMPORT: script package (đặc biệt s3v2_q3sup_fixture_abort.py, g2c_c121_grader_v3_tests.py) chạy harness NGAY KHI IMPORT (module-level), tự ghi+tự hash results gốc (pathlib.read_bytes). Trước BẤT KỲ lần chạy/import nào: copy script ra file prefix s3v2_codoc_audit_*, sửa MỌI đường output (ghi/đọc/hash) trỏ bản prefix; hoặc wrapper chặn open/read_bytes/read_text tới results gốc. Mọi file bạn ghi trong %TEMP% phải mang prefix s3v2_codoc_audit_*. Không sửa file gốc.
4. MOCK hoàn toàn: không spawn driver subprocess thật, không HTTP tới server nào, không chạy bin/clm_librarian_api_runner.ps1. Probe child-driver bằng mock exec/serialize.
5. Cổng: không sửa code/tài liệu/repo/runner/raw; không đo production; không restart; không commit/push; không đụng :8093/:8091/:8095/:8082. Không gọi /api/token hay in token.

CÔNG CỤ: [A] HTTP http://localhost:8083/api/call/<tool>, header X-Agent-Id: codo mỗi call. Nếu task phải ghi ngoài cwd: bootstrap [A] và dùng [A] write tools. Tests/script: run_project_test_script project_path="D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\21. ToolQ", runtime='python', script_content chạy python -I -B. Đọc: read_file_range (project_path="D:\0. TRIEN\1. DATA\DATA\41. CLAUDELTNAI" cho file DATA41). Write: write_new_file content_encoding='base64' UTF-8. Schema: GET http://localhost:8083/api/tools/<tool>/schema. TOOL_QUEUE_FULL/429 → chờ thưa retry.

PHẦN ĐO BẮT BUỘC (số thật tự chạy):
A. Grader tests + supervisor fixtures (bản copy prefix) qua run_project_test_script; coverage kỳ vọng ~191 test entries (60 họ spec + 40 EX2-M01 + overflow), ~86 fixture entries F-SUP 1..32. Suite pass KHÔNG đủ — xem C.
B. Evaluator ĐỘC LẬP tự viết từ DEFINITION_R7 (không dùng grader làm oracle) chấm raw Q-1/Q-2; số bất biến: nền 12/12 PASS mỗi chân; exact-v2 Q-1 set/order 4/12 delta 3/12 (3P/6F/3NM), Q-2 6/12+6/12 (6P/3F/3NM); cross-leg 0/12 NOT_POOL_CONDITIONED; inclusive MAX Q-1 S3-001 = 0.18554 (hit 1405060, pair (1,2,online_timeout,online_success)); ledger 117 graded/3 excluded_proven/0 unproven; dbrev Q1=1350110 Q2=1350781. Grader v3 CLI 2 lane phải khớp evaluator từng ca+cả chân (claim fixer ~1128 so sánh 0 diff — tự đếm lại).
C. PROBE INTEGRATION mock end-to-end TỰ DỰNG qua CHÍNH run_admission_loop / run_executor_orchestration:
   - 11 nhánh batch failure (client_exception/ok=False/exit≠0/stdout rỗng/non-JSON/driver ok=False/trip/end_trip/stop/busy/yield503): STOP trước admission, issued=0 request kế.
   - 3 ca timeout liên tiếp → STOP_TIMEOUT_CONSEC_CASES từ case-transition THẬT trong loop (15 issued, chặn ca 4) — không gọi note_case_completion ngoài loop.
   - 503 → WAIT_RECOVERY_RETRY bounded 3 giữ record gốc.
   - Persistence save/load STOP_NO_AUTO_RESUME sau lần tải nặng 2.
   - Child driver args_list serialize repr, mock exec không NameError.
   - Grader record_type_guard TRƯỚC hash/set/sort; malformed [{}]/[[]]/dbrev dict → NM không TypeError (case-level + CLI 2 lane); finite_score catch OverflowError (10**400); GREEN control không over-block.
D. Runbook vs PLAN_R7 §5A + prompt §5(b): pin Step-0 → runner S07=0/S06=1/CLM_BENCH_TRACE=1 → restart thực chứng → G-1 dbrev lúc chạy → 60 reps tag c121_s2q3b_s3 → RESTORE runner SHA 0f915090… → soak reset; timeout_reps + inclusive MAX bắt buộc, không vote verdict.

VERDICT: APPROVE / CHANGES_REQUESTED (findings EX3-Hxx/Mxx/Lxx: file+dòng, kịch bản lỗi, bằng chứng tự đo) / NOT VERIFIED + bảng số TỰ chạy + hash raw trước/sau. Ghi qua [A] write_new_file (X-Agent-Id: codo, base64 UTF-8) vào D:\0. TRIEN\1. DATA\DATA\41. CLAUDELTNAI\TOOLQ_S3V2_EXEC_PACKAGE_R2_BLIND_AUDIT_20261204.md. Nếu không ghi được file: trả NGUYÊN VĂN verdict trong final reply, kết thúc bằng END_CODOC_R2_S3V2_EXEC_AUDIT.
Flush kết quả từng bước ra file prefix riêng ngay khi có. Hết budget giữa chừng: ghi rõ phần đã đo + phần thiếu, không đoán.


## PHỤ LỤC ĐÍNH CHÍNH (leader, trước khi ghế bắt đầu đo — không phải kết quả/đánh giá)

1. Tên file CHÍNH XÁC của 3 standard R7 (đã verify SHA khớp pin, KHÔNG dùng glob rộng):
   - D:\0. TRIEN\1. DATA\DATA\41. CLAUDELTNAI\TOOLQ_S3V2_DEFINITION_A_QWEN4_R7_20261204.md (27e33dd5…)
   - D:\0. TRIEN\1. DATA\DATA\41. CLAUDELTNAI\TOOLQ_S3V2_GRADER_SPEC_A_QWEN4_R7_20261204.md (813a8b9c…)
   - D:\0. TRIEN\1. DATA\DATA\41. CLAUDELTNAI\TOOLQ_S3V2_Q3_PLAN_A_QWEN4_R7_20261204.md (c6d182f8…)
   Các tên TOOLQ_S3V2_DEFINITION_R7_20261204.md v.v. trong phần STANDARD phía trên là KHÔNG TỒN TẠI — thay bằng 3 tên này.
2. CẤM đọc/hash mọi file .bak, TOOLQ_S3V2_R7_BLIND_AUDIT_20261204.md, và .orchestrator_cache — ngoài whitelist. Glob nếu dùng phải lọc đúng whitelist TRƯỚC khi read_bytes (hash cũng là đọc).
3. Full SHA raw đã đo độc lập: s2q1 = c49e22c4eb8f5be069206310408f5a1fecd9fc508109e8b6c689292038ccd836; s2q2 = 113d4c265a7ca598bc0cc6199e26433be5f4872e2bae5c1823673399392cffdc.
