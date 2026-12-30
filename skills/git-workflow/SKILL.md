---
name: git-workflow
description: Safe local git workflow for status, diff inspection, atomic commits, and avoiding destructive operations.
---

# Git Workflow

1. Start with `git_status()` to check branch, modified files, and recent commit style.
2. Inspect targeted diffs via `run_command`: `git diff --stat` then `git diff <file>`.
3. Stage only task-related files (never `git add -A` blindly when runtime logs or secrets exist).
4. Write short imperative commit messages (`feat(...)`, `fix(...)`, `docs(...)`).
5. Never run `git reset --hard`, `git push --force`, or delete branches unless the user explicitly asks.
