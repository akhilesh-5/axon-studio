"""Odysseus-inspired Provider Connectors & Rig Cookbook Engine for Axon AI Studio."""

import json
import os
import platform
from pathlib import Path
from typing import Any, Dict, List

import httpx
import psutil

LAB_ROOT = Path(__file__).resolve().parent
CONNECTORS_FILE = LAB_ROOT / ".axon_connectors.json"

DEFAULT_CONFIG: Dict[str, Any] = {
    "openai_endpoints": [],
    "mcp_servers": [],
}

# Curated free local models scored dynamically against detected hardware (Odysseus Cookbook style)
COOKBOOK_CATALOG: List[Dict[str, Any]] = [
    {
        "tag": "huihui_ai/qwen3.5-abliterated:4b",
        "family": "Qwen3.5",
        "size_gb": 3.3,
        "vram_needed_gb": 4.2,
        "unrestricted": True,
        "thinking": True,
        "tools": True,
        "vision": True,
        "tier": "Sweet Spot (100% GPU)",
        "notes": "Best everyday RTX 4050 model: fast 100% VRAM, abliterated, thinking + vision + native tools.",
    },
    {
        "tag": "abliterant/qwen3.5-rana:4b",
        "family": "Qwen3.5 RANA",
        "size_gb": 3.3,
        "vram_needed_gb": 4.2,
        "unrestricted": True,
        "thinking": True,
        "tools": True,
        "vision": True,
        "tier": "Alternative 4B Unrestricted",
        "notes": "Community RANA abliterated Qwen3.5-4B with vision, reasoning traces, and tool calling.",
    },
    {
        "tag": "huihui_ai/qwen3.5-abliterated:9b",
        "family": "Qwen3.5",
        "size_gb": 6.6,
        "vram_needed_gb": 7.4,
        "unrestricted": True,
        "thinking": True,
        "tools": True,
        "vision": True,
        "tier": "Max IQ (Hybrid CPU/GPU)",
        "notes": "Highest local IQ that runs on 6GB VRAM + 16GB RAM. Slower on heavy searches; use 8K ctx.",
    },
    {
        "tag": "fredrezones55/Qwen3.5-Uncensored-HauhauCS-Aggressive:9b",
        "family": "Qwen3.5 Aggressive",
        "size_gb": 6.6,
        "vram_needed_gb": 7.4,
        "unrestricted": True,
        "thinking": True,
        "tools": True,
        "vision": True,
        "tier": "Max Unrestricted 9B",
        "notes": "Aggressively uncensored Qwen3.5-9B build; runs hybrid CPU/GPU on 6GB laptops.",
    },
    {
        "tag": "richardyoung/qwen3-8b-abliterated",
        "family": "Qwen3",
        "size_gb": 5.0,
        "vram_needed_gb": 5.9,
        "unrestricted": True,
        "thinking": True,
        "tools": True,
        "vision": False,
        "tier": "Balanced 8B Unrestricted",
        "notes": "Heretic-abliterated Qwen3-8B. Strong coding/reasoning with tighter VRAM footprint than 9B.",
    },
    {
        "tag": "huihui_ai/deepseek-r1-abliterated:8b",
        "family": "DeepSeek-R1",
        "size_gb": 5.0,
        "vram_needed_gb": 5.9,
        "unrestricted": True,
        "thinking": True,
        "tools": False,
        "vision": False,
        "tier": "Reasoning Specialist",
        "notes": "Unrestricted DeepSeek-R1 8B focused on math/logic/chain-of-thought reasoning.",
    },
    {
        "tag": "qwen3.5:4b",
        "family": "Qwen3.5",
        "size_gb": 3.3,
        "vram_needed_gb": 4.2,
        "unrestricted": False,
        "thinking": True,
        "tools": True,
        "vision": True,
        "tier": "Official Fast 4B",
        "notes": "Official aligned Qwen3.5-4B release. Crisp tool calling and 100% GPU speed.",
    },
    {
        "tag": "qwen2.5-coder:7b",
        "family": "Qwen2.5-Coder",
        "size_gb": 4.7,
        "vram_needed_gb": 5.6,
        "unrestricted": False,
        "thinking": False,
        "tools": True,
        "vision": False,
        "tier": "Pure Coder",
        "notes": "Fast non-thinking code generation model with clean syntax output.",
    },
]


def load_connectors() -> Dict[str, Any]:
    if CONNECTORS_FILE.exists():
        try:
            data = json.loads(CONNECTORS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "openai_endpoints": list(data.get("openai_endpoints") or []),
                    "mcp_servers": list(data.get("mcp_servers") or []),
                }
        except Exception:
            pass
    return {"openai_endpoints": [], "mcp_servers": []}


def save_connectors(config: Dict[str, Any]) -> Dict[str, Any]:
    clean = {
        "openai_endpoints": list(config.get("openai_endpoints") or []),
        "mcp_servers": list(config.get("mcp_servers") or []),
    }
    CONNECTORS_FILE.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    return clean


def _parse_mib(text: str) -> int:
    digits = "".join(ch for ch in str(text or "") if ch.isdigit())
    return int(digits) if digits else 0


def build_cookbook(gpu_list: List[Dict[str, str]], installed_tags: List[str]) -> Dict[str, Any]:
    """Scan local rig VRAM/RAM/CPU and return fit-scored model recommendations."""
    ram_total_gb = round(psutil.virtual_memory().total / (1024 ** 3), 2)
    ram_free_gb = round(psutil.virtual_memory().available / (1024 ** 3), 2)
    cpu_cores = psutil.cpu_count(logical=True) or 0
    vram_total_mb = _parse_mib(gpu_list[0].get("vram_total", "0")) if gpu_list else 0
    vram_free_mb = _parse_mib(gpu_list[0].get("vram_free", "0")) if gpu_list else 0
    vram_total_gb = round(vram_total_mb / 1024.0, 2)
    vram_free_gb = round(vram_free_mb / 1024.0, 2)
    gpu_name = gpu_list[0].get("name", "CPU-only") if gpu_list else "CPU-only"
    installed_set = {t.lower() for t in installed_tags}

    recommendations: List[Dict[str, Any]] = []
    for item in COOKBOOK_CATALOG:
        needed = float(item["vram_needed_gb"])
        if vram_total_gb >= needed:
            fit = "100% GPU"
            fit_score = 3
            recommended_ctx = 8192 if vram_total_gb <= 6.5 else 16384
        elif vram_total_gb + (ram_total_gb * 0.5) >= needed:
            fit = "Hybrid CPU/GPU"
            fit_score = 2
            recommended_ctx = 8192
        else:
            fit = "Tight / Slow"
            fit_score = 1
            recommended_ctx = 4096

        is_installed = item["tag"].lower() in installed_set or (
            ":" not in item["tag"] and f"{item['tag'].lower()}:latest" in installed_set
        )
        recommendations.append({
            **item,
            "fit": fit,
            "fit_score": fit_score,
            "recommended_ctx": recommended_ctx,
            "installed": is_installed,
        })

    recommendations.sort(key=lambda r: (-r["fit_score"], not r["unrestricted"], not r["installed"], r["size_gb"]))
    return {
        "rig": {
            "os": f"{platform.system()} {platform.release()}",
            "gpu_name": gpu_name,
            "vram_total_gb": vram_total_gb,
            "vram_free_gb": vram_free_gb,
            "ram_total_gb": ram_total_gb,
            "ram_free_gb": ram_free_gb,
            "cpu_cores_logical": cpu_cores,
            "kv_cache_type": os.environ.get("OLLAMA_KV_CACHE_TYPE", "q8_0"),
            "flash_attention": os.environ.get("OLLAMA_FLASH_ATTENTION", "1"),
            "ollama_models_dir": os.environ.get("OLLAMA_MODELS", r"D:\OllamaModels"),
        },
        "models": recommendations,
    }


async def probe_openai_endpoint(base_url: str, api_key: str = "") -> Dict[str, Any]:
    """Check health & list models from any OpenAI-compatible server (LM Studio, llama.cpp, OpenRouter, etc.)."""
    url = base_url.rstrip("/")
    if not url.endswith("/v1") and "/v1/" not in url:
        models_url = f"{url}/v1/models"
    else:
        models_url = f"{url}/models"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(models_url, headers=headers)
            if resp.status_code != 200:
                return {"ok": False, "status": resp.status_code, "error": resp.text[:300]}
            data = resp.json()
            ids = [m.get("id") for m in (data.get("data") or []) if m.get("id")]
            return {"ok": True, "models": ids[:40], "url": models_url}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "url": models_url}
