"""Workspace, File, AST Symbol Search, Shell, System Info, Web Search, and Skill tools."""

import ast
import asyncio
import ctypes
import html
import os
import platform
import re
import socket
import subprocess
import urllib.parse
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import html2text
import httpx
import psutil
from ddgs import DDGS

from memory_engine import MEMORY

LAB_ROOT = Path(__file__).resolve().parent
DEFAULT_WORKSPACE = LAB_ROOT / "workspace"
SKILLS_ROOT = LAB_ROOT / "skills"

DEFAULT_WORKSPACE.mkdir(parents=True, exist_ok=True)
(DEFAULT_WORKSPACE / "uploads").mkdir(parents=True, exist_ok=True)
(DEFAULT_WORKSPACE / "downloads").mkdir(parents=True, exist_ok=True)
SKILLS_ROOT.mkdir(parents=True, exist_ok=True)


@dataclass
class SkillInfo:
    name: str
    slug: str
    description: str
    path: str
    enabled: bool = True


def _resolve_workspace_path(workspace: Path, raw_path: str) -> Path:
    """Resolve relative paths against workspace; allow explicit existing drive paths too."""
    p = Path(raw_path.strip() or ".")
    if not p.is_absolute():
        return (workspace / p).resolve()
    return p.resolve()


def list_dir(workspace: Path, path: str = ".") -> Dict[str, Any]:
    """List directory contents with type and size."""
    target = _resolve_workspace_path(workspace, path)
    if not target.exists():
        return {"error": f"Path does not exist: {target}"}
    if not target.is_dir():
        return {"error": f"Not a directory: {target}"}

    items: List[Dict[str, Any]] = []
    try:
        entries = sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        for entry in entries[:200]:
            try:
                size = entry.stat().st_size if entry.is_file() else None
            except OSError:
                size = None
            items.append({
                "name": entry.name,
                "type": "dir" if entry.is_dir() else "file",
                "size_bytes": size,
                "path": str(entry),
            })
        return {"directory": str(target), "count": len(items), "items": items}
    except Exception as exc:
        return {"error": str(exc)}


def read_file(workspace: Path, path: str, start_line: int = 1, end_line: int = 250) -> Dict[str, Any]:
    """Read lines from a text file safely with line numbers."""
    target = _resolve_workspace_path(workspace, path)
    if not target.is_file():
        return {"error": f"File not found: {target}"}
    try:
        start = max(1, int(start_line))
        end = max(start, min(start + 400, int(end_line)))
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        total = len(lines)
        sliced = lines[start - 1 : end]
        numbered = "\n".join(f"{idx}: {line}" for idx, line in enumerate(sliced, start=start))
        return {
            "path": str(target),
            "start_line": start,
            "end_line": min(end, total),
            "total_lines": total,
            "content": numbered,
        }
    except Exception as exc:
        return {"error": str(exc)}


def write_file(workspace: Path, path: str, content: str) -> Dict[str, Any]:
    """Create or overwrite a file in the workspace or target path."""
    target = _resolve_workspace_path(workspace, path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {
            "status": "ok",
            "path": str(target),
            "bytes_written": len(content.encode("utf-8")),
        }
    except Exception as exc:
        return {"error": str(exc)}


def edit_file(workspace: Path, path: str, target_text: str, replacement_text: str) -> Dict[str, Any]:
    """Replace an exact snippet inside an existing file."""
    target = _resolve_workspace_path(workspace, path)
    if not target.is_file():
        return {"error": f"File not found: {target}"}
    try:
        original = target.read_text(encoding="utf-8")
        if target_text not in original:
            return {"error": "Exact target text was not found in file."}
        count = original.count(target_text)
        updated = original.replace(target_text, replacement_text)
        target.write_text(updated, encoding="utf-8")
        return {"status": "ok", "path": str(target), "replacements": count}
    except Exception as exc:
        return {"error": str(exc)}


def search_files(workspace: Path, pattern: str, path: str = ".") -> Dict[str, Any]:
    """Search files under path for a case-insensitive substring or regex."""
    root = _resolve_workspace_path(workspace, path)
    if not root.exists():
        return {"error": f"Path not found: {root}"}
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error:
        rx = re.compile(re.escape(pattern), re.IGNORECASE)

    matches: List[Dict[str, Any]] = []
    skip_dirs = {".git", ".venv", "__pycache__", "node_modules"}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for fname in filenames:
            fpath = Path(dirpath) / fname
            try:
                if fpath.stat().st_size > 1_500_000:
                    continue
                for lineno, line in enumerate(fpath.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
                    if rx.search(line):
                        matches.append({"file": str(fpath), "line": lineno, "text": line[:200]})
                        if len(matches) >= 50:
                            return {"matches": matches, "truncated": True}
            except Exception:
                continue
    return {"matches": matches, "truncated": False}


def _compact_cli_output(text: str, limit: int = 5000) -> str:
    """Keep high-signal head+tail of verbose command logs to conserve model context."""
    cleaned = "\n".join(line.rstrip() for line in (text or "").splitlines() if line.strip() or len(text) < 1000).strip()
    if len(cleaned) <= limit:
        return cleaned
    head = cleaned[: limit // 3]
    tail = cleaned[-(limit - len(head) - 64) :]
    omitted = len(cleaned) - len(head) - len(tail)
    return f"{head}\n... [{omitted} chars omitted for context efficiency] ...\n{tail}"


def find_symbols(workspace: Path, path: str) -> Dict[str, Any]:
    """Extract classes, functions, and line ranges from a source file without reading the whole file."""
    target = _resolve_workspace_path(workspace, path)
    if not target.is_file():
        return {"error": f"File not found: {target}"}
    try:
        src = target.read_text(encoding="utf-8", errors="replace")
        symbols: List[Dict[str, Any]] = []
        if target.suffix.lower() in (".py", ".pyw"):
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    kind = "class" if isinstance(node, ast.ClassDef) else "def"
                    symbols.append({
                        "kind": kind,
                        "name": node.name,
                        "start_line": node.lineno,
                        "end_line": getattr(node, "end_lineno", node.lineno),
                    })
            symbols.sort(key=lambda s: s["start_line"])
        else:
            rx = re.compile(r"^\s*(?:export\s+)?(?:async\s+)?(?:function|class|def|fn|func)\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)
            for lineno, line in enumerate(src.splitlines(), start=1):
                m = rx.match(line)
                if m:
                    symbols.append({"kind": "symbol", "name": m.group(1), "start_line": lineno})
        return {
            "path": str(target),
            "total_lines": len(src.splitlines()),
            "symbols": symbols[:120],
        }
    except Exception as exc:
        return {"path": str(target), "error": str(exc)}


def hidden_subprocess_kwargs() -> Dict[str, Any]:
    """Return Win32 flags suppressing console creation and window flash across child processes."""
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        "startupinfo": si,
    }


def query_gpu_nvml() -> List[Dict[str, str]]:
    """Query NVIDIA GPU telemetry directly via NVML DLL without spawning nvidia-smi."""
    if os.name != "nt":
        return []
    nvml = None
    for dll_path in (
        r"C:\Windows\System32\nvml.dll",
        r"C:\Program Files\NVIDIA Corporation\NVSMI\nvml.dll",
        "nvml.dll",
    ):
        try:
            nvml = ctypes.WinDLL(dll_path)
            break
        except OSError:
            continue
    if nvml is None:
        return []

    class _NvmlMem(ctypes.Structure):
        _fields_ = [
            ("total", ctypes.c_ulonglong),
            ("free", ctypes.c_ulonglong),
            ("used", ctypes.c_ulonglong),
        ]

    if nvml.nvmlInit_v2() != 0:
        return []
    gpus: List[Dict[str, str]] = []
    try:
        count = ctypes.c_uint()
        if nvml.nvmlDeviceGetCount_v2(ctypes.byref(count)) != 0:
            return []
        drv_buf = ctypes.create_string_buffer(80)
        driver_ver = ""
        if nvml.nvmlSystemGetDriverVersion(drv_buf, 80) == 0:
            driver_ver = drv_buf.value.decode("utf-8", errors="ignore").strip()
        for idx in range(count.value):
            handle = ctypes.c_void_p()
            if nvml.nvmlDeviceGetHandleByIndex_v2(idx, ctypes.byref(handle)) != 0:
                continue
            name_buf = ctypes.create_string_buffer(96)
            name = (
                name_buf.value.decode("utf-8", errors="ignore").strip()
                if nvml.nvmlDeviceGetName(handle, name_buf, 96) == 0
                else f"NVIDIA GPU {idx}"
            )
            mem = _NvmlMem()
            if nvml.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(mem)) == 0:
                mib = 1024 * 1024
                entry = {
                    "name": name,
                    "vram_total": f"{mem.total // mib} MiB",
                    "vram_free": f"{mem.free // mib} MiB",
                    "vram_used": f"{mem.used // mib} MiB",
                }
                if driver_ver:
                    entry["driver_version"] = driver_ver
                gpus.append(entry)
    except Exception:
        return []
    finally:
        try:
            nvml.nvmlShutdown()
        except Exception:
            pass
    return gpus


def run_command(workspace: Path, command: str, cwd: Optional[str] = None, timeout: int = 45) -> Dict[str, Any]:
    """Execute a shell/PowerShell command silently (CREATE_NO_WINDOW) inside the workspace."""
    work_dir = _resolve_workspace_path(workspace, cwd) if cwd else workspace
    if not work_dir.exists():
        work_dir = workspace
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            cwd=str(work_dir),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(5, min(120, int(timeout))),
            **hidden_subprocess_kwargs(),
        )
        stdout = _compact_cli_output(proc.stdout or "", limit=5500)
        stderr = _compact_cli_output(proc.stderr or "", limit=3000)
        return {
            "exit_code": proc.returncode,
            "cwd": str(work_dir),
            "stdout": stdout,
            "stderr": stderr,
        }
    except subprocess.TimeoutExpired:
        return {"error": f"Command timed out after {timeout}s"}
    except Exception as exc:
        return {"error": str(exc)}


def get_system_info() -> Dict[str, Any]:
    """Return exact Windows hardware and OS specs (CPU, GPU, VRAM, RAM, Disk, OS) without CMD popups."""
    sys_name = platform.system()
    rel = platform.release()
    ver = platform.version()
    if sys_name == "Windows" and rel == "10":
        try:
            if int(ver.split(".")[-1]) >= 22000:
                rel = "11"
        except Exception:
            pass

    info: Dict[str, Any] = {
        "hostname": socket.gethostname(),
        "os": f"{sys_name} {rel} ({ver})",
        "architecture": platform.machine(),
        "cpu_cores_logical": psutil.cpu_count(logical=True),
        "cpu_cores_physical": psutil.cpu_count(logical=False),
        "ram_total_gb": round(psutil.virtual_memory().total / (1024 ** 3), 2),
        "ram_available_gb": round(psutil.virtual_memory().available / (1024 ** 3), 2),
        "disks": [],
        "gpus": [],
    }

    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
            info["disks"].append({
                "drive": part.mountpoint,
                "total_gb": round(usage.total / (1024 ** 3), 2),
                "free_gb": round(usage.free / (1024 ** 3), 2),
            })
        except Exception:
            continue

    sub_kw = hidden_subprocess_kwargs()
    try:
        ps_res = subprocess.run(
            [
                "powershell", "-NoProfile", "-Command",
                "$cpu=(Get-CimInstance Win32_Processor | Select-Object -First 1); "
                "$cs=(Get-CimInstance Win32_ComputerSystem | Select-Object -First 1); "
                "Write-Output ($cpu.Name + '|' + $cs.Manufacturer + ' ' + $cs.Model)"
            ],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=6, **sub_kw,
        )
        parts = (ps_res.stdout or "").strip().split("|")
        if parts and parts[0]:
            info["cpu_name"] = parts[0].strip()
        if len(parts) > 1 and parts[1].strip():
            info["device_model"] = parts[1].strip()
    except Exception:
        pass

    nvml_gpus = query_gpu_nvml()
    if nvml_gpus:
        info["gpus"].extend(nvml_gpus)
    else:
        try:
            nv = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total,memory.free,driver_version", "--format=csv,noheader"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, **sub_kw,
            )
            if nv.returncode == 0 and nv.stdout.strip():
                for line in nv.stdout.strip().splitlines():
                    cols = [c.strip() for c in line.split(",")]
                    if len(cols) >= 4:
                        info["gpus"].append({
                            "name": cols[0],
                            "vram_total": cols[1],
                            "vram_free": cols[2],
                            "driver_version": cols[3],
                        })
                    else:
                        info["gpus"].append({"raw": line.strip()})
        except Exception:
            pass

    try:
        ig = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name -join '; '"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, **sub_kw,
        )
        if ig.stdout.strip():
            info["display_adapters"] = ig.stdout.strip()
    except Exception:
        pass

    return info


def _sync_ddgs_search(query: str, max_results: int) -> List[Dict[str, str]]:
    """Run ddgs metasearch synchronously inside a worker thread."""
    hits: List[Dict[str, str]] = []
    for r in DDGS().text(query, safesearch="off", max_results=max_results):
        hits.append({
            "title": str(r.get("title") or "").strip(),
            "url": str(r.get("href") or r.get("url") or "").strip(),
            "snippet": str(r.get("body") or r.get("snippet") or "").strip(),
        })
    return hits


async def web_search(query: str, max_results: int = 6) -> Dict[str, Any]:
    """Privacy-preserving live web search via ddgs metasearch with Bing HTML fallback."""
    max_results = max(1, min(10, int(max_results)))
    results: List[Dict[str, str]] = []

    try:
        results = await asyncio.to_thread(_sync_ddgs_search, query, max_results)
    except Exception:
        results = []

    if not results:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        }
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get("https://www.bing.com/search", params={"q": query, "adlt": "off"}, headers=headers)
                for block in re.findall(r"<li[^>]+class=['\"]b_algo['\"][^>]*>([\s\S]*?)</li>", resp.text, re.I):
                    link_m = re.search(r"<h2[^>]*>\s*<a[^>]+href=['\"]([^'\"]+)['\"][^>]*>([\s\S]*?)</a>", block, re.I)
                    if not link_m:
                        continue
                    snip_m = re.search(r"<p[^>]*>([\s\S]*?)</p>", block, re.I)
                    title = html.unescape(re.sub(r"<[^>]+>", "", link_m.group(2))).strip()
                    url = html.unescape(link_m.group(1)).strip()
                    snippet = html.unescape(re.sub(r"<[^>]+>", "", snip_m.group(1))).strip() if snip_m else ""
                    results.append({"title": title, "url": url, "snippet": snippet})
                    if len(results) >= max_results:
                        break
        except Exception as exc:
            return {"query": query, "error": str(exc), "results": []}

    payload: Dict[str, Any] = {"query": query, "count": len(results), "results": results}
    if not results:
        payload["note"] = "Search returned 0 results. Inform the user or broaden the query once rather than repeating the same search."
    return payload


async def fetch_webpage(url: str, max_chars: int = 12000) -> Dict[str, Any]:
    """Fetch a webpage and convert HTML content into clean Markdown text."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"
    }
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            ctype = resp.headers.get("content-type", "")
            if "html" in ctype.lower():
                conv = html2text.HTML2Text()
                conv.ignore_links = False
                conv.ignore_images = True
                conv.body_width = 0
                text = conv.handle(resp.text)
            else:
                text = resp.text
            text = re.sub(r"\n{3,}", "\n\n", text).strip()
            return {
                "url": str(resp.url),
                "status": resp.status_code,
                "content": text[: max(1000, int(max_chars))],
                "truncated": len(text) > int(max_chars),
            }
    except Exception as exc:
        return {"url": url, "error": str(exc)}


async def download_file(workspace: Path, url: str, filename: Optional[str] = None) -> Dict[str, Any]:
    """Download a remote file into <workspace>/downloads/ for inspection and browser download."""
    headers = {"User-Agent": "Mozilla/5.0"}
    max_bytes = 50 * 1024 * 1024
    try:
        downloads_dir = workspace / "downloads"
        downloads_dir.mkdir(parents=True, exist_ok=True)
        if not filename:
            raw_name = Path(urllib.parse.urlparse(url).path).name or "downloaded_file.bin"
            filename = re.sub(r"[^A-Za-z0-9._-]", "_", raw_name)
        else:
            filename = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).name)

        dest = downloads_dir / filename
        total = 0
        async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as client:
            async with client.stream("GET", url, headers=headers) as resp:
                resp.raise_for_status()
                with open(dest, "wb") as fh:
                    async for chunk in resp.aiter_bytes(65536):
                        total += len(chunk)
                        if total > max_bytes:
                            raise ValueError("Download exceeded 50 MB limit.")
                        fh.write(chunk)
        return {
            "status": "downloaded",
            "filename": filename,
            "path": str(dest),
            "bytes": total,
        }
    except Exception as exc:
        return {"url": url, "error": str(exc)}


async def deep_research(query: str, max_sources: int = 3) -> Dict[str, Any]:
    """Odysseus-style multi-step research: search web, fetch top unique URLs, return condensed sources."""
    max_sources = max(1, min(5, int(max_sources)))
    search_res = await web_search(query, max_results=max(6, max_sources + 2))
    hits = search_res.get("results") or []
    sources: List[Dict[str, Any]] = []
    seen_urls: set[str] = set()
    for hit in hits:
        url = (hit.get("url") or "").strip()
        if not url or url in seen_urls or not url.startswith(("http://", "https://")):
            continue
        seen_urls.add(url)
        page = await fetch_webpage(url, max_chars=4500)
        if page.get("content"):
            sources.append({
                "title": hit.get("title", ""),
                "url": page.get("url", url),
                "snippet": hit.get("snippet", ""),
                "excerpt": page["content"][:3200],
            })
        if len(sources) >= max_sources:
            break
    return {
        "query": query,
        "search_count": len(hits),
        "fetched_count": len(sources),
        "sources": sources,
    }


def git_status(workspace: Path) -> Dict[str, Any]:
    """Inspect git branch, status, and recent commits in the active workspace without shell clutter."""
    try:
        kw = hidden_subprocess_kwargs()
        st = subprocess.run(
            ["git", "status", "-sb"], cwd=str(workspace), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=8, **kw,
        )
        if st.returncode != 0:
            return {"is_git_repo": False, "error": (st.stderr or st.stdout or "Not a git repository").strip()}
        lg = subprocess.run(
            ["git", "log", "--oneline", "-n", "8"], cwd=str(workspace), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=8, **kw,
        )
        return {
            "is_git_repo": True,
            "workspace": str(workspace),
            "status": (st.stdout or "").strip(),
            "recent_commits": (lg.stdout or "").strip().splitlines(),
        }
    except Exception as exc:
        return {"is_git_repo": False, "error": str(exc)}


async def http_request(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    body: Optional[str] = None,
    timeout: int = 15,
) -> Dict[str, Any]:
    """Lightweight REST connector tool for testing local services or external HTTP APIs."""
    m = (method or "GET").upper().strip()
    if m not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"}:
        return {"error": f"Unsupported HTTP method: {m}"}
    if not str(url).startswith(("http://", "https://")):
        return {"error": "URL must start with http:// or https://"}
    try:
        async with httpx.AsyncClient(timeout=max(3, min(45, int(timeout))), follow_redirects=True) as client:
            resp = await client.request(m, url, headers=headers or {}, content=body)
            return {
                "url": str(resp.url),
                "method": m,
                "status_code": resp.status_code,
                "content_type": resp.headers.get("content-type", ""),
                "body": _compact_cli_output(resp.text or "", limit=4500),
            }
    except Exception as exc:
        return {"url": url, "method": m, "error": str(exc)}


# --- Skills Management (Antigravity-style SKILL.md progressive disclosure) ---

def _parse_frontmatter(text: str, fallback_name: str) -> tuple[str, str]:
    name = fallback_name
    desc = "Custom local agent skill"
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            fm = parts[1]
            m_name = re.search(r"^name:\s*(.+)$", fm, re.MULTILINE)
            m_desc = re.search(r"^description:\s*(.+)$", fm, re.MULTILINE)
            if m_name:
                name = m_name.group(1).strip().strip("'\"")
            if m_desc:
                desc = m_desc.group(1).strip().strip("'\"")
    return name, desc


def ensure_default_skills() -> None:
    """Seed helpful Antigravity-compatible starter skills if skills directory is empty."""
    defaults = {
        "deep-web-research": (
            "---\n"
            "name: deep-web-research\n"
            "description: Multi-step live web research workflow using web_search and fetch_webpage to synthesize verified answers with citations.\n"
            "---\n\n"
            "# Deep Web Research Skill\n\n"
            "1. Run 2-3 targeted `web_search` queries covering different angles of the topic.\n"
            "2. Pick the highest-authority primary URLs and inspect them using `fetch_webpage`.\n"
            "3. Cross-check dates, specifications, and numbers directly from the fetched pages.\n"
            "4. Summarize concisely with direct source links.\n"
        ),
        "python-project-builder": (
            "---\n"
            "name: python-project-builder\n"
            "description: Scaffold, implement, and test Python modules and CLI/web scripts directly inside the active workspace.\n"
            "---\n\n"
            "# Python Project Builder Skill\n\n"
            "1. Inspect the active workspace via `list_dir` before making changes.\n"
            "2. Write modular, documented files using `write_file` and keep helpers clean.\n"
            "3. Verify syntax and unit tests using `run_command` (`python -m unittest` or `pytest`).\n"
            "4. Report exact file paths and observed test results.\n"
        ),
    }
    for slug, content in defaults.items():
        skill_dir = SKILLS_ROOT / slug
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            skill_dir.mkdir(parents=True, exist_ok=True)
            skill_md.write_text(content, encoding="utf-8")


ensure_default_skills()


def list_skills() -> List[Dict[str, Any]]:
    """Discover all skills stored in D:\\Lab\\skills."""
    ensure_default_skills()
    items: List[Dict[str, Any]] = []
    for entry in sorted(SKILLS_ROOT.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_dir():
            skill_file = entry / "SKILL.md"
            if skill_file.exists():
                text = skill_file.read_text(encoding="utf-8", errors="replace")
                name, desc = _parse_frontmatter(text, entry.name)
                disabled_flag = (entry / ".disabled").exists()
                items.append({
                    "slug": entry.name,
                    "name": name,
                    "description": desc,
                    "path": str(skill_file),
                    "enabled": not disabled_flag,
                })
        elif entry.is_file() and entry.suffix.lower() == ".md":
            text = entry.read_text(encoding="utf-8", errors="replace")
            name, desc = _parse_frontmatter(text, entry.stem)
            items.append({
                "slug": entry.stem,
                "name": name,
                "description": desc,
                "path": str(entry),
                "enabled": True,
            })
    return items


def read_skill(name_or_slug: str) -> Dict[str, Any]:
    """Read the full SKILL.md instructions for an installed skill."""
    clean = re.sub(r"[^A-Za-z0-9._-]", "", name_or_slug)
    candidates = [
        SKILLS_ROOT / clean / "SKILL.md",
        SKILLS_ROOT / f"{clean}.md",
    ]
    for cand in candidates:
        if cand.is_file():
            return {"skill": clean, "path": str(cand), "content": cand.read_text(encoding="utf-8", errors="replace")}
    for s in list_skills():
        if s["name"].lower() == name_or_slug.lower() or s["slug"].lower() == name_or_slug.lower():
            return {"skill": s["name"], "path": s["path"], "content": Path(s["path"]).read_text(encoding="utf-8", errors="replace")}
    return {"error": f"Skill not found: {name_or_slug}"}


def save_uploaded_skill(filename: str, raw_bytes: bytes) -> Dict[str, Any]:
    """Install a skill from an uploaded .md file or .zip archive containing SKILL.md."""
    base_slug = re.sub(r"[^A-Za-z0-9_-]", "-", Path(filename).stem.lower()).strip("-") or "custom-skill"
    if filename.lower().endswith(".zip"):
        import io

        dest_dir = SKILLS_ROOT / base_slug
        dest_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            for member in zf.infolist():
                member_path = Path(member.filename)
                if member_path.is_absolute() or ".." in member_path.parts:
                    continue
                target = dest_dir / member_path
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(member))
        if not (dest_dir / "SKILL.md").exists():
            nested = list(dest_dir.glob("*/SKILL.md"))
            if nested:
                (dest_dir / "SKILL.md").write_text(nested[0].read_text(encoding="utf-8"), encoding="utf-8")
        return {"status": "installed", "slug": base_slug, "path": str(dest_dir)}

    text = raw_bytes.decode("utf-8", errors="replace")
    name, _ = _parse_frontmatter(text, base_slug)
    slug = re.sub(r"[^A-Za-z0-9_-]", "-", name.lower()).strip("-") or base_slug
    dest_dir = SKILLS_ROOT / slug
    dest_dir.mkdir(parents=True, exist_ok=True)
    if not text.lstrip().startswith("---"):
        text = f"---\nname: {slug}\ndescription: Custom uploaded skill ({filename})\n---\n\n{text}"
    skill_path = dest_dir / "SKILL.md"
    skill_path.write_text(text, encoding="utf-8")
    return {"status": "installed", "slug": slug, "path": str(skill_path)}


# Ollama JSON Tool Schemas (OpenAI/Qwen function-calling format)
TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_system_info",
            "description": "Inspect this Windows laptop's exact hardware specs (CPU, GPU, VRAM, RAM, Disk space, OS, device model).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and subdirectories inside the active workspace or an absolute folder path.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Relative or absolute folder path (default '.')"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_symbols",
            "description": "List classes, functions, and line ranges inside a code file before calling read_file (saves context tokens).",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "File path to inspect"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file from disk with line numbers.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path to read"},
                    "start_line": {"type": "integer", "description": "1-based start line (default 1)"},
                    "end_line": {"type": "integer", "description": "1-based end line (default 250)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file on disk inside the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Target file path"},
                    "content": {"type": "string", "description": "Full text content to write"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace an exact text snippet inside an existing file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path to edit"},
                    "target_text": {"type": "string", "description": "Exact existing snippet to match"},
                    "replacement_text": {"type": "string", "description": "New text to replace it with"},
                },
                "required": ["path", "target_text", "replacement_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Search code or text across files in a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Text or regex pattern"},
                    "path": {"type": "string", "description": "Directory path (default '.')"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a PowerShell command, script, or test in the active workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Command to execute"},
                    "cwd": {"type": "string", "description": "Optional working directory"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the live internet for up-to-date information, documentation, news, or solutions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search keywords"},
                    "max_results": {"type": "integer", "description": "Number of results (1-10, default 6)"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_webpage",
            "description": "Download a webpage URL and convert it to readable Markdown text.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "HTTP/HTTPS URL"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "download_file",
            "description": "Download a file from a URL directly into the workspace downloads folder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Remote file URL"},
                    "filename": {"type": "string", "description": "Optional local filename"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_skill",
            "description": "Load full Markdown instructions for one of the active installed skills.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Skill name or slug"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "deep_research",
            "description": "Multi-step web research: runs search and fetches top unique primary webpages for synthesis.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Research topic or question"},
                    "max_sources": {"type": "integer", "description": "Number of sources to fetch (1-5, default 3)"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember_fact",
            "description": "Save or update a persistent fact, preference, or project note across sessions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "Short unique label (e.g. 'preferred_stack')"},
                    "content": {"type": "string", "description": "Fact or note to remember"},
                    "category": {"type": "string", "description": "Optional category (preference, project, rig, general)"},
                },
                "required": ["key", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall_memory",
            "description": "Search persistent cross-session user memory stored locally in SQLite.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search keywords (empty lists recent memories)"},
                    "limit": {"type": "integer", "description": "Max items to return (default 8)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "forget_memory",
            "description": "Delete a saved persistent memory entry by its numeric id.",
            "parameters": {
                "type": "object",
                "properties": {"memory_id": {"type": "integer", "description": "ID returned by recall_memory"}},
                "required": ["memory_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_status",
            "description": "Inspect git branch, working tree status, and recent commits in the active workspace.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "http_request",
            "description": "Send an HTTP REST request (GET/POST/PUT/PATCH/DELETE) to a local service or external API connector.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Target HTTP/HTTPS URL"},
                    "method": {"type": "string", "description": "HTTP verb (default GET)"},
                    "headers": {"type": "object", "description": "Optional JSON object of request headers"},
                    "body": {"type": "string", "description": "Optional raw request body string"},
                },
                "required": ["url"],
            },
        },
    },
]


async def execute_tool(workspace: Path, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Dispatch a single agent tool call cleanly and return JSON-serializable result."""
    try:
        if name == "get_system_info":
            return get_system_info()
        if name == "list_dir":
            return list_dir(workspace, str(args.get("path", ".")))
        if name == "find_symbols":
            return find_symbols(workspace, str(args.get("path", "")))
        if name == "read_file":
            return read_file(workspace, str(args.get("path", "")), args.get("start_line", 1), args.get("end_line", 250))
        if name == "write_file":
            return write_file(workspace, str(args.get("path", "")), str(args.get("content", "")))
        if name == "edit_file":
            return edit_file(workspace, str(args.get("path", "")), str(args.get("target_text", "")), str(args.get("replacement_text", "")))
        if name == "search_files":
            return search_files(workspace, str(args.get("pattern", "")), str(args.get("path", ".")))
        if name == "run_command":
            return run_command(workspace, str(args.get("command", "")), args.get("cwd"))
        if name == "web_search":
            return await web_search(str(args.get("query", "")), args.get("max_results", 6))
        if name == "fetch_webpage":
            return await fetch_webpage(str(args.get("url", "")))
        if name == "download_file":
            return await download_file(workspace, str(args.get("url", "")), args.get("filename"))
        if name == "read_skill":
            return read_skill(str(args.get("name", "")))
        if name == "deep_research":
            return await deep_research(str(args.get("query", "")), args.get("max_sources", 3))
        if name == "remember_fact":
            return MEMORY.remember(str(args.get("key", "")), str(args.get("content", "")), str(args.get("category", "general")))
        if name == "recall_memory":
            return {"memories": MEMORY.recall(str(args.get("query", "")), args.get("limit", 8))}
        if name == "forget_memory":
            return MEMORY.forget(args.get("memory_id", -1))
        if name == "git_status":
            return git_status(workspace)
        if name == "http_request":
            return await http_request(
                str(args.get("url", "")),
                str(args.get("method", "GET")),
                args.get("headers") if isinstance(args.get("headers"), dict) else None,
                str(args.get("body")) if args.get("body") is not None else None,
            )
        return {"error": f"Unknown tool: {name}"}
    except Exception as exc:
        return {"error": f"Tool execution failure ({name}): {exc}"}
