---
name: data-analysis-python
description: Inspect CSV, JSON, log, or tabular files via short Python scripts instead of dumping raw files into context.
---

# Data Analysis (Python, Context-Safe)

1. Never `read_file` a large CSV/JSON/log in full. Write and run a short Python one-liner via `run_command` to inspect schema, row count, nulls, and summary stats.
2. For CSV/TSV, use stdlib `csv` or `pandas` if installed; print head (5 rows), column names, and numeric summaries only.
3. For JSON/JSONL, print top-level keys, array lengths, and a single sample record.
4. Save cleaned outputs or charts into the workspace directory so they appear in the Files sidebar for download.
5. Report exact observed numbers and file paths.
