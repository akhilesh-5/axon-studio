---
name: tool-routing-playbook
description: Choose the fastest, most token-efficient tool sequence for coding, web, API, and memory tasks on small local models.
---

# Tool Routing Playbook (4B–9B Optimized)

1. **Simple Q&A / greeting:** Answer directly — no tool calls.
2. **Code exploration:** `search_files` or `find_symbols` first -> bounded `read_file(start_line, end_line)`. Never read entire large files upfront.
3. **Editing code:** `edit_file` for targeted changes; `write_file` only for new files. Always run tests via `run_command` afterward.
4. **Live web:** 1–2 focused `web_search` queries for quick facts; `deep_research(query, max_sources=3)` when synthesizing multiple articles. Never repeat identical queries.
5. **Local/remote APIs:** `http_request` to probe endpoints cleanly before writing client code.
6. **Hardware/VRAM:** `get_system_info()` for specs; never guess GPU/RAM numbers.
7. **On tool error:** Read the exact error message, adjust arguments once, and report honestly if still blocked.
