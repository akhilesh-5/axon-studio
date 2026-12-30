"""Local Antigravity-Style Agentic AI Studio Server (Axon Studio)."""

import asyncio
import base64
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from agent_engine import OLLAMA_API_BASE, stream_agent_chat
from connectors_engine import build_cookbook, load_connectors, probe_openai_endpoint, save_connectors
from memory_engine import MEMORY
from tools_engine import (
    DEFAULT_WORKSPACE,
    LAB_ROOT,
    SKILLS_ROOT,
    hidden_subprocess_kwargs,
    list_skills,
    query_gpu_nvml,
    save_uploaded_skill,
)

# Ensure pythonw.exe (which sets stdout/stderr to None) never crashes uvicorn logging
if sys.stdout is None or sys.stderr is None:
    _log_fh = open(LAB_ROOT / "studio.log", "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = _log_fh
    if sys.stderr is None:
        sys.stderr = _log_fh

STUDIO_HOST = os.environ.get("AXON_HOST", "127.0.0.8")
STUDIO_PORT = int(os.environ.get("AXON_PORT", "8420"))
INDEX_PATH = LAB_ROOT / "index.html"
STATE_FILE = LAB_ROOT / ".studio_state.json"


def _load_state() -> Dict[str, Any]:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            ws = Path(data.get("workspace", str(DEFAULT_WORKSPACE)))
            if ws.exists() and ws.is_dir():
                return {"workspace": ws}
        except Exception:
            pass
    return {"workspace": DEFAULT_WORKSPACE}


STATE = _load_state()


def _save_state() -> None:
    try:
        STATE_FILE.write_text(json.dumps({"workspace": str(STATE["workspace"])}), encoding="utf-8")
    except Exception:
        pass


async def homepage(_request: Request):
    if INDEX_PATH.exists():
        return HTMLResponse(INDEX_PATH.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>index.html not found</h1>", status_code=404)


async def get_status(_request: Request):
    ollama_online = False
    running_models = []
    async with httpx.AsyncClient(timeout=4.0) as client:
        try:
            r = await client.get(f"{OLLAMA_API_BASE}/api/ps")
            if r.status_code == 200:
                ollama_online = True
                running_models = r.json().get("models", [])
        except Exception:
            pass

    gpu_info = ""
    nvml_gpus = query_gpu_nvml()
    if nvml_gpus:
        g0 = nvml_gpus[0]
        gpu_info = f"{g0['name']}, {g0['vram_used']}, {g0['vram_total']}"
    else:
        try:
            proc = await asyncio.create_subprocess_exec(
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total",
                "--format=csv,noheader",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **hidden_subprocess_kwargs(),
            )
            out, _ = await proc.communicate()
            gpu_info = out.decode("utf-8", errors="ignore").strip()
        except Exception:
            pass

    return JSONResponse({
        "ollama_online": ollama_online,
        "running_models": running_models,
        "gpu": gpu_info,
        "url": f"http://{STUDIO_HOST}:{STUDIO_PORT}",
        "workspace": str(STATE["workspace"]),
    })


async def get_models(_request: Request):
    async with httpx.AsyncClient(timeout=8.0) as client:
        try:
            resp = await client.get(f"{OLLAMA_API_BASE}/api/tags")
            return JSONResponse(resp.json())
        except Exception as exc:
            return JSONResponse({"error": str(exc), "models": []}, status_code=500)


async def pull_model(request: Request):
    data = await request.json()
    model_name = (data.get("model") or "").strip()
    if not model_name:
        return JSONResponse({"error": "Model name required"}, status_code=400)

    async def stream_pull():
        async with httpx.AsyncClient(timeout=None) as client:
            try:
                async with client.stream(
                    "POST",
                    f"{OLLAMA_API_BASE}/api/pull",
                    json={"name": model_name, "stream": True},
                ) as resp:
                    async for line in resp.aiter_lines():
                        if line.strip():
                            yield (line + "\n").encode("utf-8")
            except Exception as exc:
                yield (json.dumps({"error": str(exc)}) + "\n").encode("utf-8")

    return StreamingResponse(stream_pull(), media_type="application/x-ndjson")


async def chat_endpoint(request: Request):
    data = await request.json()
    model = data.get("model") or "huihui_ai/qwen3.5-abliterated:4b"
    messages = data.get("messages", [])
    role = data.get("role", "autonomous")
    agent_mode = bool(data.get("agent_mode", True))
    auto_web_search = bool(data.get("auto_web_search", False))
    deep_research_mode = bool(data.get("deep_research", False))
    unrestricted = bool(data.get("unrestricted", True))
    think = bool(data.get("think", True))
    num_ctx = int(data.get("num_ctx", 8192))
    provider_base_url = str(data.get("provider_base_url") or "").strip()
    provider_api_key = str(data.get("provider_api_key") or "").strip()

    return StreamingResponse(
        stream_agent_chat(
            model=model,
            messages=messages,
            workspace=STATE["workspace"],
            role_key=role,
            agent_mode=agent_mode,
            auto_web_search=auto_web_search,
            think=think,
            num_ctx=num_ctx,
            unrestricted=unrestricted,
            deep_research_mode=deep_research_mode,
            provider_base_url=provider_base_url,
            provider_api_key=provider_api_key,
        ),
        media_type="application/x-ndjson",
    )


async def unload_model(request: Request):
    data = await request.json()
    model_name = (data.get("model") or "").strip()
    if not model_name:
        return JSONResponse({"error": "Model name required"}, status_code=400)
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            r = await client.post(
                f"{OLLAMA_API_BASE}/api/generate",
                json={"model": model_name, "prompt": "", "keep_alive": 0},
            )
            return JSONResponse({"ok": r.status_code == 200, "model": model_name, "status": r.status_code})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)


async def api_cookbook(_request: Request):
    installed_tags = []
    async with httpx.AsyncClient(timeout=6.0) as client:
        try:
            resp = await client.get(f"{OLLAMA_API_BASE}/api/tags")
            if resp.status_code == 200:
                installed_tags = [m.get("name", "") for m in (resp.json().get("models") or []) if m.get("name")]
        except Exception:
            pass
    gpus = query_gpu_nvml()
    return JSONResponse(build_cookbook(gpus, installed_tags))


async def api_list_memory(request: Request):
    q = (request.query_params.get("q") or "").strip()
    items = MEMORY.recall(query=q, limit=60) if q else MEMORY.list_all(limit=80)
    return JSONResponse({"memories": items})


async def api_save_memory(request: Request):
    data = await request.json()
    res = MEMORY.remember(
        str(data.get("key") or ""),
        str(data.get("content") or ""),
        str(data.get("category") or "general"),
    )
    code = 400 if res.get("error") else 200
    return JSONResponse({"result": res, "memories": MEMORY.list_all(limit=80)}, status_code=code)


async def api_delete_memory(request: Request):
    mid = request.path_params.get("mid", "-1")
    res = MEMORY.forget(int(mid)) if str(mid).isdigit() else {"error": "Invalid id"}
    return JSONResponse({"result": res, "memories": MEMORY.list_all(limit=80)})


async def api_get_connectors(_request: Request):
    return JSONResponse(load_connectors())


async def api_save_connectors(request: Request):
    data = await request.json()
    saved = save_connectors(data if isinstance(data, dict) else {})
    return JSONResponse(saved)


async def api_probe_connector(request: Request):
    data = await request.json()
    base_url = str(data.get("base_url") or "").strip()
    api_key = str(data.get("api_key") or "").strip()
    if not base_url:
        return JSONResponse({"ok": False, "error": "base_url required"}, status_code=400)
    res = await probe_openai_endpoint(base_url, api_key)
    return JSONResponse(res)


async def get_workspace(_request: Request):
    return JSONResponse({"workspace": str(STATE["workspace"])})


async def set_workspace(request: Request):
    data = await request.json()
    raw = (data.get("workspace") or "").strip()
    if not raw:
        return JSONResponse({"error": "Empty workspace path"}, status_code=400)
    target = Path(raw).resolve()
    target.mkdir(parents=True, exist_ok=True)
    (target / "uploads").mkdir(exist_ok=True)
    (target / "downloads").mkdir(exist_ok=True)
    STATE["workspace"] = target
    _save_state()
    return JSONResponse({"workspace": str(target)})


async def list_workspace_files(_request: Request):
    ws: Path = STATE["workspace"]
    files = []
    skip_dirs = {".git", ".venv", "__pycache__", "node_modules"}
    try:
        for dirpath, dirnames, filenames in os.walk(ws):
            dirnames[:] = sorted([d for d in dirnames if d not in skip_dirs])
            rel_dir = Path(dirpath).relative_to(ws)
            if len(rel_dir.parts) > 3:
                continue
            for fname in sorted(filenames):
                full = Path(dirpath) / fname
                try:
                    size = full.stat().st_size
                except OSError:
                    size = 0
                files.append({
                    "name": fname,
                    "rel_path": str(full.relative_to(ws)).replace("\\", "/"),
                    "path": str(full),
                    "size_bytes": size,
                    "folder": str(rel_dir).replace("\\", "/") if str(rel_dir) != "." else "",
                })
                if len(files) >= 300:
                    break
        return JSONResponse({"workspace": str(ws), "files": files})
    except Exception as exc:
        return JSONResponse({"workspace": str(ws), "files": [], "error": str(exc)})


async def upload_files(request: Request):
    ws: Path = STATE["workspace"]
    uploads_dir = ws / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    form = await request.form()
    uploaded_items = []
    image_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
    text_exts = {
        ".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".json", ".md", ".txt",
        ".csv", ".yaml", ".yml", ".toml", ".sql", ".sh", ".ps1", ".bat", ".xml", ".log",
    }

    for _, file_obj in form.multi_items():
        if not hasattr(file_obj, "filename") or not file_obj.filename:
            continue
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(file_obj.filename).name)
        raw_bytes = await file_obj.read()
        dest = uploads_dir / safe_name
        dest.write_bytes(raw_bytes)

        ext = dest.suffix.lower()
        is_img = ext in image_exts
        item: Dict[str, Any] = {
            "name": safe_name,
            "path": str(dest),
            "rel_path": f"uploads/{safe_name}",
            "size_bytes": len(raw_bytes),
            "is_image": is_img,
        }
        if is_img:
            from urllib.parse import quote
            item["url"] = f"/api/files/download?path={quote(str(dest))}&inline=1"
        elif ext in text_exts or len(raw_bytes) <= 200_000:
            try:
                item["text_preview"] = raw_bytes.decode("utf-8", errors="replace")[:8000]
            except Exception:
                pass
        uploaded_items.append(item)

    return JSONResponse({"uploaded": uploaded_items})


async def download_workspace_file(request: Request):
    raw_path = request.query_params.get("path", "").strip()
    inline = request.query_params.get("inline", "") == "1"
    if not raw_path:
        return JSONResponse({"error": "Missing path parameter"}, status_code=400)

    ws: Path = STATE["workspace"]
    p = Path(raw_path)
    target = (ws / p).resolve() if not p.is_absolute() else p.resolve()
    if not target.is_file():
        return JSONResponse({"error": "File not found"}, status_code=404)
    if inline:
        return FileResponse(str(target))
    return FileResponse(str(target), filename=target.name)


async def read_workspace_file(request: Request):
    data = await request.json()
    raw_path = (data.get("path") or "").strip()
    ws: Path = STATE["workspace"]
    p = Path(raw_path)
    target = (ws / p).resolve() if not p.is_absolute() else p.resolve()
    if not target.is_file():
        return JSONResponse({"error": "File not found"}, status_code=404)
    try:
        content = target.read_text(encoding="utf-8", errors="replace")[:50000]
        return JSONResponse({"path": str(target), "name": target.name, "content": content})
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


async def delete_workspace_file(request: Request):
    data = await request.json()
    raw_path = (data.get("path") or "").strip()
    if not raw_path:
        return JSONResponse({"error": "Missing path parameter"}, status_code=400)
    ws: Path = STATE["workspace"].resolve()
    p = Path(raw_path)
    target = (ws / p).resolve() if not p.is_absolute() else p.resolve()
    try:
        target.relative_to(ws)
    except ValueError:
        return JSONResponse({"error": "Refusing to delete outside active workspace"}, status_code=403)
    if not target.exists():
        return JSONResponse({"error": "File not found"}, status_code=404)
    try:
        if target.is_file() or target.is_symlink():
            target.unlink()
        else:
            return JSONResponse({"error": "Target is a directory, not a file"}, status_code=400)
        return JSONResponse({"status": "deleted", "path": str(target)})
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


async def api_list_skills(_request: Request):
    return JSONResponse({"skills": list_skills(), "skills_dir": str(SKILLS_ROOT)})


async def api_upload_skill(request: Request):
    form = await request.form()
    installed = []
    for _, file_obj in form.multi_items():
        if not hasattr(file_obj, "filename") or not file_obj.filename:
            continue
        raw = await file_obj.read()
        res = save_uploaded_skill(file_obj.filename, raw)
        installed.append(res)
    return JSONResponse({"installed": installed, "skills": list_skills()})


async def api_create_skill(request: Request):
    data = await request.json()
    name = (data.get("name") or "").strip()
    description = (data.get("description") or "").strip() or "Custom local skill"
    instructions = (data.get("instructions") or "").strip()
    if not name or not instructions:
        return JSONResponse({"error": "Name and instructions are required"}, status_code=400)

    slug = re.sub(r"[^A-Za-z0-9_-]", "-", name.lower()).strip("-") or "custom-skill"
    content = f"---\nname: {slug}\ndescription: {description}\n---\n\n{instructions}\n"
    res = save_uploaded_skill(f"{slug}.md", content.encode("utf-8"))
    return JSONResponse({"created": res, "skills": list_skills()})


async def api_toggle_skill(request: Request):
    data = await request.json()
    slug = re.sub(r"[^A-Za-z0-9._-]", "", data.get("slug", ""))
    enabled = bool(data.get("enabled", True))
    skill_dir = SKILLS_ROOT / slug
    if not skill_dir.is_dir():
        return JSONResponse({"error": "Skill directory not found"}, status_code=404)
    flag = skill_dir / ".disabled"
    if enabled and flag.exists():
        flag.unlink()
    elif not enabled:
        flag.write_text("disabled", encoding="utf-8")
    return JSONResponse({"skills": list_skills()})


async def api_delete_skill(request: Request):
    slug = re.sub(r"[^A-Za-z0-9._-]", "", request.path_params.get("slug", ""))
    skill_dir = SKILLS_ROOT / slug
    if skill_dir.is_dir():
        shutil.rmtree(skill_dir, ignore_errors=True)
    elif (SKILLS_ROOT / f"{slug}.md").is_file():
        (SKILLS_ROOT / f"{slug}.md").unlink()
    return JSONResponse({"skills": list_skills()})


routes = [
    Route("/", homepage),
    Route("/api/status", get_status),
    Route("/api/models", get_models),
    Route("/api/models/pull", pull_model, methods=["POST"]),
    Route("/api/models/unload", unload_model, methods=["POST"]),
    Route("/api/cookbook", api_cookbook),
    Route("/api/chat", chat_endpoint, methods=["POST"]),
    Route("/api/memory", api_list_memory),
    Route("/api/memory", api_save_memory, methods=["POST"]),
    Route("/api/memory/{mid}", api_delete_memory, methods=["DELETE"]),
    Route("/api/connectors", api_get_connectors),
    Route("/api/connectors", api_save_connectors, methods=["POST"]),
    Route("/api/connectors/probe", api_probe_connector, methods=["POST"]),
    Route("/api/workspace", get_workspace),
    Route("/api/workspace", set_workspace, methods=["POST"]),
    Route("/api/files", list_workspace_files),
    Route("/api/files/upload", upload_files, methods=["POST"]),
    Route("/api/files/download", download_workspace_file),
    Route("/api/files/read", read_workspace_file, methods=["POST"]),
    Route("/api/files/delete", delete_workspace_file, methods=["POST"]),
    Route("/api/skills", api_list_skills),
    Route("/api/skills/upload", api_upload_skill, methods=["POST"]),
    Route("/api/skills/create", api_create_skill, methods=["POST"]),
    Route("/api/skills/toggle", api_toggle_skill, methods=["POST"]),
    Route("/api/skills/{slug}", api_delete_skill, methods=["DELETE"]),
]

app = Starlette(routes=routes)

if __name__ == "__main__":
    print(f"[*] Axon AI Studio starting at http://{STUDIO_HOST}:{STUDIO_PORT} (Ollama: {OLLAMA_API_BASE})")
    uvicorn.run(app, host=STUDIO_HOST, port=STUDIO_PORT, log_level="warning")
