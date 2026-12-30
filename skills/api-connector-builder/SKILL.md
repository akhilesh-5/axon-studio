---
name: api-connector-builder
description: Inspect, test, and integrate local services, OpenAI-compatible endpoints, or external REST APIs using http_request.
---

# API & Connector Builder

1. Probe the target endpoint directly using `http_request(url, method="GET")` before writing wrapper code.
2. For OpenAI-compatible servers (LM Studio, llama.cpp, vLLM, OpenRouter), test `<base_url>/v1/models` first to verify auth and available model IDs.
3. Handle timeouts, non-200 status codes, and malformed JSON explicitly.
4. Verify any generated client/script with a real unit test or live smoke test via `run_command`.
