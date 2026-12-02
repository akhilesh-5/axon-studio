# Axon AI Studio

Offline-first local agentic command center (`http://127.0.0.8:8420`) running **Ollama** with **Qwen 3.5 9B (`huihui_ai/qwen3.5-abliterated:9b`)** on NVIDIA RTX 4050 + DDR5 RAM.

---

## Key Features

* **Local Thinking & Tool-Calling Engine ([agent_engine.py](file:///D:/Lab/agent_engine.py))**:
  * Supports structured `thinking` traces (`<think>`) via the **Deep Think** toggle alongside autonomous multi-step tool execution (`max_steps = 16`, `num_ctx = 8192` default / `16384` selectable with `q8_0` KV cache & Flash Attention).
  * Automatically compacts stale prior tool outputs to prevent context overflow while keeping system instructions and tool schemas pinned.
  * Applies Karpathy engineering discipline (*Think Before Coding*, *Simplicity First*, *Surgical Changes*, *Goal-Driven Execution*) directly in the agent runtime.
* **12 Workspace, Research & Inspection Tools ([tools_engine.py](file:///D:/Lab/tools_engine.py))**:
  * `find_symbols` (Python AST + regex outline before bounded reads), `read_file`, `write_file`, `edit_file`, `search_files`, `list_dir`, silent `run_command` (head+tail compacted), `get_system_info`, `web_search`, `fetch_webpage`, `download_file`, and `read_skill`.
* **Curated Progressive-Disclosure Skills (`skills/*/SKILL.md`)**:
  * `karpathy-guidelines` · `systematic-debugging` · `writing-plans` · `tdd-verification` · `security-audit` · `avoid-ai-writing` · `caveman-concise` · `ai-ml-research` · `deep-web-research` · `python-project-builder`.

---

## Launch & Usage

* **Silent Desktop Launch:** Run `launch_studio.bat` or `launch_studio.pyw` (starts `ollama serve` with `OLLAMA_MODELS=D:\OllamaModels`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`, starts Starlette/Uvicorn on `127.0.0.8:8420`, and opens Brave app mode).
* **Tests:**
  ```powershell
  D:\Lab\.venv\Scripts\python.exe -m unittest discover -s tests -v
  ```
