---
name: systematic-debugging
description: Root-cause debugging workflow for bugs, failing tests, tracebacks, or unexpected behavior. Always use before proposing fixes.
---

# Systematic Debugging Workflow

Never apply random shotgun fixes. Follow this strict 4-step sequence:

1. **Reproduce & Observe**:
   - Run the failing command or read the exact traceback/logs via `run_command` or `read_file`.
   - Identify the exact file, line number, input data, and observed error.
2. **Trace Upstream**:
   - Use `find_symbols` / `search_files` to inspect callers, state mutations, types, and config values feeding the failing line.
   - Form one clear root-cause hypothesis backed by observed evidence.
3. **Apply Minimal Fix**:
   - Fix the underlying cause (not symptoms) with `edit_file`. Keep existing error handling and edge cases intact.
4. **Verify End-to-End**:
   - Re-run the exact reproduction command and full test suite to confirm the fix passes with zero regressions.
