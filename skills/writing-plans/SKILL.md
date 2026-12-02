---
name: writing-plans
description: Structured multi-step planning before implementing new features, complex refactors, or multi-file projects.
---

# Architecture & Implementation Planning

Use before writing code on any non-trivial multi-file task:

1. **Survey First**:
   - Map existing modules (`list_dir`, `find_symbols`, `search_files`) and check existing helpers, dependencies, and test setup.
2. **Design Minimal Architecture**:
   - Split responsibilities into clear files and single-purpose functions.
   - Define inputs, outputs, error paths, and edge cases explicitly.
3. **Sequence Verifiable Steps**:
   - List ordered concrete tasks where each step ends with a runnable check (compile check, unit test, API probe).
4. **Execute Step-by-Step**:
   - Implement each file cleanly, verify incrementally, and run the full test suite before reporting done.
