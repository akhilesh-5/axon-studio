---
name: odysseus-deep-research
description: Multi-step Odysseus-style web research workflow using deep_research, web_search, and fetch_webpage to synthesize verified cited reports.
---

# Odysseus Deep Research Workflow

1. Call `deep_research(query, max_sources=3)` (or up to `5` for broad topics) to search and fetch primary sources in one step.
2. Check if any specific claim needs a primary follow-up via `fetch_webpage(url)`.
3. Cross-check dates, version numbers, specs, and benchmarks directly from fetched excerpts.
4. Deliver a clear, structured report: **Bottom Line -> Key Findings -> Direct Source URLs -> Open Gaps**.
5. Never repeat identical `web_search` queries or cite URLs you did not fetch/observe.
