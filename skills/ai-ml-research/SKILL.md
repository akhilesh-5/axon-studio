---
name: ai-ml-research
description: Rigorous AI/ML engineering and academic literature workflow for benchmarking, arXiv papers, Ollama/vLLM inference, and experiment analysis.
---

# AI/ML & Academic Research Workflow

1. **Literature Grounding**:
   - Search primary sources (`web_search` on `arxiv.org`, official repos, Hugging Face, Ollama) and inspect full abstracts/methods via `fetch_webpage`.
   - Separate verified reported numbers from hypotheses or extrapolations.
2. **Model & Hardware Sizing**:
   - Account for parameter count, quantization (Q4_K_M / Q8_0), KV-cache VRAM overhead (`num_ctx`), and offload ratios on local GPUs (e.g., 6 GB RTX 4050 + DDR5 RAM).
3. **Experimental Rigor**:
   - Always specify dataset, baseline, metrics, temperature/seed, and observed latency/throughput (`tok/s`) when comparing models or prompts.
