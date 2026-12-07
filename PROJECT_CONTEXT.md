# Project Context

This file is generated for CA routing. Read it before opening source files.

- Root: `D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator`
- Generated: 2026-12-07T17:18:14
- Files indexed: 1139

## First Actions

1. `cache_status` -> `get_project_summary` -> (if has_session_log) `get_usage_stats`
2. Navigate: `find_symbol(name)` -> lay range_id -> `read_file_range` (<=200 lines)
3. KHONG doc `.orchestrator_cache/INDEX.json` raw -- dung tool query
4. Sau write: `validate_file` -> `cache_delta`

## Search Routing

| Goal | Tool | Use search_code when |
|------|------|----------------------|
| Find function/class def | `find_symbol` | find_symbol misses |
| Filter files by group/LOC | `query_index` | -- |
| Find callers/imports | `search_code` | always valid |
| Regex pattern search | `search_code` | always valid |

Guardrail: NOT first tool in session -- NOT replacing find_symbol for defs -- escape `.()+-` in regex

## Groups

- `config`: 55 files, 20145 LOC
- `doc`: 360 files, 29869 LOC
- `entrypoint`: 1 files, 17573 LOC
- `script`: 15 files, 1410 LOC
- `source`: 168 files, 95741 LOC
- `test`: 506 files, 111191 LOC
- `ui`: 5 files, 10352 LOC
- `unknown`: 29 files, 4049 LOC

## Highest Value Files

- `orchestrator_server.py` | group `entrypoint` | lang `python` | LOC 17573 | weight 24: large_file: use symbols, search, or bounded ranges before full read
- `code_tools.py` | group `source` | lang `python` | LOC 20167 | weight 20: large_file: use symbols, search, or bounded ranges before full read
- `surgical_mapper.py` | group `source` | lang `python` | LOC 2445 | weight 20: large_file: use symbols, search, or bounded ranges before full read
- `tools_v15.py` | group `source` | lang `python` | LOC 8870 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/web_ui/matrix.js` | group `source` | lang `javascript` | LOC 3986 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/tools/write/core.py` | group `source` | lang `python` | LOC 2270 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/tools/search.py` | group `source` | lang `python` | LOC 2082 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/web_views.py` | group `source` | lang `python` | LOC 1389 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/session/store.py` | group `source` | lang `python` | LOC 2226 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/search_snapshots.py` | group `source` | lang `python` | LOC 1426 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/graph/tools.py` | group `source` | lang `python` | LOC 1405 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/web_ui/main.html` | group `ui` | lang `html` | LOC 2922 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/server/mcp_stdio.py` | group `source` | lang `python` | LOC 1626 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/server/audit_writer.py` | group `source` | lang `python` | LOC 1553 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/t4_bridge.py` | group `source` | lang `python` | LOC 914 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `ledger_sweep.py` | group `source` | lang `python` | LOC 900 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/core/ca_policy_matrix.py` | group `source` | lang `python` | LOC 920 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/tools/ocr_review.py` | group `source` | lang `python` | LOC 758 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/tools/read/context.py` | group `source` | lang `python` | LOC 794 | weight 15: large_file: use symbols, search, or bounded ranges before full read
- `orchestrator/lifecycle/restart_control_service.py` | group `source` | lang `python` | LOC 891 | weight 15: large_file: use symbols, search, or bounded ranges before full read

## Entrypoints

- `orchestrator_server.py`: HTTP/MCP server that exposes project tools.

## Hotspots

- `orchestrator_server.py`: complexity 4192, 17573 LOC, group `entrypoint`
- `code_tools.py`: complexity 3763, 20167 LOC, group `source`
- `tools_v15.py`: complexity 1881, 8870 LOC, group `source`
- `orchestrator/web_ui/matrix.js`: complexity 817, 3986 LOC, group `source`
- `surgical_mapper.py`: complexity 595, 2445 LOC, group `source`
- `examples/mcp_175_tool_rag.html`: complexity 569, 5 LOC, group `ui`
- `orchestrator/tools/write/core.py`: complexity 548, 2270 LOC, group `source`
- `orchestrator/tools/search.py`: complexity 524, 2082 LOC, group `source`
- `orchestrator/web_views.py`: complexity 486, 1389 LOC, group `source`
- `orchestrator/session/store.py`: complexity 438, 2226 LOC, group `source`

## Deterministic Rules

- No internal AI/model/proxy tools are required.
- No crawler tools are part of this workflow.
- Preserve human-language text unless the user requests rewriting or translation.
- Treat files over 500 LOC as large: read symbols or bounded ranges first.
- Never read `.orchestrator_cache/INDEX.json` raw -- use `get_project_summary` or `query_index`.
- Use `find_symbol` before `read_file_range` for large files (>500 LOC).
