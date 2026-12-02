---
name: tdd-verification
description: Test-driven implementation and mandatory verification-before-completion gate. Use when implementing features or verifying fixes.
---

# TDD & Verification-Before-Completion Gate

Evidence before assertions—always:

1. **Define Success Criteria**:
   - Write concrete `unittest` or `pytest` cases covering normal behavior, boundary inputs, and error cases.
2. **Run Tests via `run_command`**:
   - Never assume code works from reading it alone. Execute the test runner and inspect stdout, stderr, and exit code.
3. **Zero Fabricated Results**:
   - Report only exact test counts, file paths, symbol names, and command outputs actually observed after the final edit.
   - If a test failed or was skipped, report that honestly and fix before declaring success.
