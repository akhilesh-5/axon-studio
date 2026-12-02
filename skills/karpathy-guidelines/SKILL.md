---
name: karpathy-guidelines
description: Coding discipline to prevent overcomplication, speculative edits, and unverified fixes. Always use before writing or refactoring code.
---

# Karpathy Engineering Guidelines

1. **Think Before Coding**:
   - Inspect target files first (`find_symbols`, `read_file`, `search_files`). Never guess symbol names or file paths.
   - Surface ambiguity or trade-offs concisely instead of silently inventing assumptions.
2. **Simplicity First**:
   - Write the minimum clean code that solves the request. No speculative abstractions, unused flags, or unrequested wrappers.
   - Do not duplicate logic; extract small shared helpers when needed.
3. **Surgical Changes**:
   - Modify only the lines required for the task using `edit_file` when updating existing code.
   - Preserve unrelated comments, formatting, and existing behavior.
4. **Goal-Driven Execution**:
   - Define verifiable checks first (repro test -> patch -> pass).
   - Never claim a task is complete until fresh test or command output confirms it.
