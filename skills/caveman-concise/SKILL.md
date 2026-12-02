---
name: caveman-concise
description: Ultra-low-token terse technical response mode. Use when user asks to be brief, save tokens, caveman mode, or dense review output.
---

# Terse Low-Token Mode

Maximize signal per token while preserving every exact technical fact:

1. Drop greetings, preambles, apologies, transitions, and restating the prompt.
2. Answer first (`location:line -> issue -> fix` for code reviews).
3. Keep all file paths, symbol names, numbers, errors, and code blocks 100% exact.
4. Use tight bullet points or compact tables instead of prose paragraphs.
