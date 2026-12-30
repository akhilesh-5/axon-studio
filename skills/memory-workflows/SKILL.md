---
name: memory-workflows
description: Manage persistent cross-session SQLite memory using remember_fact, recall_memory, and forget_memory.
---

# Persistent Memory Workflows

1. When the user shares a lasting preference, tech stack, hardware detail, or ongoing project decision, call `remember_fact(key, content, category)`.
2. Before asking the user to repeat context, call `recall_memory(query)` to check what is already stored locally.
3. Use short, stable keys (e.g. `preferred_lang`, `rig_gpu`, `active_repo`) so updates overwrite cleanly instead of duplicating entries.
4. Keep entries factual and concise; delete stale entries with `forget_memory(memory_id)`.
