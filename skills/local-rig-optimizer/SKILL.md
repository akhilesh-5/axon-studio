---
name: local-rig-optimizer
description: Diagnose laptop GPU VRAM, system RAM, Ollama KV cache, and recommend the best unrestricted or thinking model for the rig.
---

# Local Rig Optimizer

1. Run `get_system_info()` to read exact GPU VRAM, RAM, CPU threads, and disk space.
2. Remember key VRAM constraints on 6 GB laptops (e.g., RTX 4050 6141 MiB):
   - **4B Q4_K_M (~3.3 GB):** Fits **100% GPU** with room for `8K–16K` context (`q8_0` KV cache). Best everyday speed.
   - **7B–8B Q4_K_M (~4.7–5.0 GB):** Tight fit; keep `num_ctx` at `4096–8192` and close heavy GPU apps.
   - **9B Q4_K_M (~6.6 GB):** Hybrid CPU/GPU offload when desktop apps use VRAM; highest IQ but slower on multi-step searches.
3. Recommend keeping `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`, and `OLLAMA_KEEP_ALIVE=15m`.
4. Use `POST /api/models/unload` (or `Rig -> Unload`) before switching models to reclaim VRAM cleanly.
