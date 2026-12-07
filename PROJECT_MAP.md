# Project Map

- Schema: 2
- Generated: 2026-12-07T17:18:14
- Root: `D:\0. TRIEN\1. DATA\DATA\5. VIBE APP\1. APP\8. ToolA\project-orchestrator`
- Files indexed: 1139

## Groups

- `config`: 55 files, 20145 LOC
- `doc`: 360 files, 29869 LOC
- `entrypoint`: 1 files, 17573 LOC
- `script`: 15 files, 1410 LOC
- `source`: 168 files, 95741 LOC
- `test`: 506 files, 111191 LOC
- `ui`: 5 files, 10352 LOC
- `unknown`: 29 files, 4049 LOC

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

## Agent Usage

- Start with `.orchestrator_cache/INDEX.json` for routing.
- Prefer `PROJECT_CONTEXT.md` for a compact route guide before opening source.
- Use function/class refs to call `read_file_range` only on the needed line span.
- Use per-file cache JSON for imports, purpose, and symbol details before opening source.
