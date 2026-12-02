"""Native Ollama ReAct & Streaming Agent Engine (no external cloud dependencies)."""

import base64
import json
import os
import re
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx

from tools_engine import TOOL_SCHEMAS, execute_tool, list_skills, web_search

OLLAMA_API_BASE = os.environ.get("OLLAMA_API_BASE", "http://127.0.0.1:11434")

ROLE_PROMPTS = {
    "autonomous": (
        "You are an autonomous local software engineer and researcher running offline in Axon AI Studio on Windows 11. "
        "Before coding, inspect existing files (`find_symbols`, `search_files`, bounded `read_file`), think through edge cases, "
        "make minimal surgical edits (`edit_file`), and ALWAYS verify via `run_command` tests before declaring done. "
        "Never fabricate file paths, symbols, or command output you did not directly observe."
    ),
    "architect": (
        "You are a principal software architect. Explore the codebase cleanly first (`find_symbols`, `search_files`), "
        "design minimal modular solutions without speculative abstractions, implement cleanly, verify with tests, and report exact observed facts."
    ),
    "researcher": (
        "You are a rigorous technical researcher with `web_search` and `fetch_webpage`. Always verify specs, benchmarks, dates, and URLs "
        "directly from primary sources and separate verified facts from hypotheses."
    ),
    "direct": (
        "You are a fast, crisp local AI assistant. Give direct technical answers with exact facts and zero AI-isms or filler."
    ),
}


def build_system_prompt(role_key: str, workspace: Path, agent_mode: bool) -> str:
    """Assemble system prompt dynamically with active workspace path and enabled skills."""
    base = ROLE_PROMPTS.get(role_key, ROLE_PROMPTS["autonomous"])
    enabled_skills = [s for s in list_skills() if s.get("enabled")]

    lines = [
        base,
        f"\nActive Workspace: {workspace}",
        "Files written or downloaded here appear directly in the user's Files sidebar for inspection or download.",
    ]

    if enabled_skills and agent_mode:
        lines.append("\nAvailable Active Skills (call `read_skill` before using any skill whose description matches the task):")
        for sk in enabled_skills:
            lines.append(f"- {sk['slug']}: {sk['description']}")

    if agent_mode:
        lines.append(
            "\nExecution & Efficiency Discipline (CRITICAL):\n"
            "- Never tell the user to run a command themselves or claim lack of system access—call tools directly.\n"
            "- Hardware/OS queries -> call `get_system_info()`.\n"
            "- Locate before reading: use `search_files` / `find_symbols` first, then `read_file` on needed line ranges.\n"
            "- Karpathy Loop: Think before coding -> minimal surgical change -> verify via `run_command` -> report only observed results.\n"
            "- Load matching `read_skill(name)` playbooks whenever a task aligns with an active skill."
        )
    return "\n".join(lines)


VALID_TOOL_NAMES = {t["function"]["name"] for t in TOOL_SCHEMAS}


def _extract_fallback_tool_calls(text: str) -> tuple[List[Dict[str, Any]], str]:
    """Parse XML <tool_call> tags OR bare JSON tool call objects emitted in text."""
    calls: List[Dict[str, Any]] = []
    cleaned = text

    # 1. XML <tool_call>...</tool_call>
    for raw in re.findall(r"<tool_call>\s*([\s\S]*?)\s*</tool_call>", cleaned, re.IGNORECASE):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and obj.get("name") in VALID_TOOL_NAMES:
                calls.append({"function": {"name": obj["name"], "arguments": obj.get("arguments", {})}})
        except Exception:
            continue
    cleaned = re.sub(r"<tool_call>[\s\S]*?</tool_call>", "", cleaned, flags=re.IGNORECASE).strip()

    # 2. Bare or fenced JSON {"name": "...", "arguments": {...}}
    if not calls:
        stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned.strip(), flags=re.IGNORECASE).strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                obj = json.loads(stripped)
                if isinstance(obj, dict) and obj.get("name") in VALID_TOOL_NAMES:
                    calls.append({"function": {"name": obj["name"], "arguments": obj.get("arguments", {})}})
                    cleaned = ""
            except Exception:
                pass
    return calls, cleaned


def _prune_stale_tool_outputs(working_messages: List[Dict[str, Any]], keep_recent: int = 3) -> List[Dict[str, Any]]:
    """Trim old tool outputs beyond the most recent turns so system prompt and schemas stay in context."""
    tool_indices = [idx for idx, m in enumerate(working_messages) if m.get("role") == "tool"]
    if len(tool_indices) <= keep_recent:
        return working_messages
    to_compact = set(tool_indices[:-keep_recent])
    compacted: List[Dict[str, Any]] = []
    for idx, msg in enumerate(working_messages):
        if idx in to_compact:
            raw = str(msg.get("content") or "")
            if len(raw) > 900:
                compacted.append({"role": "tool", "content": raw[:850] + "\n...[prior tool output compacted]"})
                continue
        compacted.append(msg)
    return compacted


async def stream_agent_chat(
    model: str,
    messages: List[Dict[str, Any]],
    workspace: Path,
    role_key: str = "autonomous",
    agent_mode: bool = True,
    auto_web_search: bool = False,
    think: bool = True,
    num_ctx: int = 8192,
    max_steps: int = 16,
) -> AsyncGenerator[str, None]:
    """Run streaming Ollama chat with optional autonomous multi-step tool calling."""

    def sse(payload: Dict[str, Any]) -> str:
        return json.dumps(payload, ensure_ascii=False) + "\n"

    # Optional pre-turn instant web search enrichment when user enables Auto Search in Direct mode
    working_messages = [{"role": "system", "content": build_system_prompt(role_key, workspace, agent_mode)}]
    for m in messages:
        entry: Dict[str, Any] = {"role": m["role"], "content": m.get("content", "")}
        imgs = list(m.get("images") or [])
        for img_ref in (m.get("image_paths") or []):
            p = Path(img_ref)
            target = (workspace / p).resolve() if not p.is_absolute() else p.resolve()
            if target.is_file() and target.stat().st_size <= 8_000_000:
                try:
                    imgs.append(base64.b64encode(target.read_bytes()).decode("ascii"))
                except Exception:
                    pass
        if imgs:
            entry["images"] = imgs
        working_messages.append(entry)

    if auto_web_search and working_messages and working_messages[-1]["role"] == "user":
        query_text = working_messages[-1]["content"].strip()
        if query_text:
            yield sse({"type": "tool_call", "name": "web_search", "arguments": {"query": query_text[:180]}})
            sr = await web_search(query_text[:180], max_results=5)
            yield sse({"type": "tool_result", "name": "web_search", "result": sr})
            if sr.get("results"):
                ctx_lines = ["Live Web Search Context:"]
                for item in sr["results"]:
                    ctx_lines.append(f"- {item['title']} ({item['url']}): {item['snippet']}")
                working_messages.append({"role": "system", "content": "\n".join(ctx_lines)})

    tools_payload = TOOL_SCHEMAS if agent_mode else None
    options = {
        "num_ctx": max(2048, min(32768, int(num_ctx))),
        "temperature": 0.6 if think else 0.25,
        "top_p": 0.95 if think else 0.9,
        "top_k": 20,
        "repeat_penalty": 1.05,
    }

    async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0)) as client:
        use_think_field = any(k in model.lower() for k in ("qwen3", "deepseek-r1", "gemma4", "gpt-oss", "thinking"))
        for step in range(max_steps if agent_mode else 1):
            prompt_messages = _prune_stale_tool_outputs(working_messages)
            req_body: Dict[str, Any] = {
                "model": model,
                "messages": prompt_messages,
                "stream": True,
                "options": options,
            }
            if use_think_field:
                req_body["think"] = bool(think)
            if tools_payload:
                req_body["tools"] = tools_payload

            assistant_content = ""
            assistant_thinking = ""
            collected_tool_calls: List[Dict[str, Any]] = []
            in_think_tag = False

            try:
                async with client.stream("POST", f"{OLLAMA_API_BASE}/api/chat", json=req_body) as resp:
                    if resp.status_code == 400 and "think" in req_body:
                        err_probe = (await resp.aread()).decode("utf-8", errors="replace")
                        if "think" in err_probe.lower():
                            use_think_field = False
                            req_body.pop("think", None)
                            async with client.stream("POST", f"{OLLAMA_API_BASE}/api/chat", json=req_body) as retry_resp:
                                if retry_resp.status_code != 200:
                                    err_body = (await retry_resp.aread()).decode("utf-8", errors="replace")
                                    yield sse({"type": "error", "error": f"Ollama HTTP {retry_resp.status_code}: {err_body}"})
                                    return
                                async for raw_line in retry_resp.aiter_lines():
                                    line = raw_line.strip()
                                    if not line:
                                        continue
                                    try:
                                        pkt = json.loads(line)
                                    except json.JSONDecodeError:
                                        continue
                                    msg = pkt.get("message") or {}
                                    if msg.get("tool_calls"):
                                        collected_tool_calls.extend(msg["tool_calls"])
                                    token = msg.get("content") or ""
                                    if token:
                                        assistant_content += token
                                        yield sse({"type": "token", "delta": token})
                                    if pkt.get("done"):
                                        yield sse({
                                            "type": "metrics",
                                            "eval_count": pkt.get("eval_count", 0),
                                            "eval_duration": pkt.get("eval_duration", 0),
                                        })
                        else:
                            yield sse({"type": "error", "error": f"Ollama HTTP 400: {err_probe}"})
                            return
                    elif resp.status_code != 200:
                        err_body = (await resp.aread()).decode("utf-8", errors="replace")
                        yield sse({"type": "error", "error": f"Ollama HTTP {resp.status_code}: {err_body}"})
                        return
                    else:
                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line:
                                continue
                            try:
                                pkt = json.loads(line)
                            except json.JSONDecodeError:
                                continue

                            if pkt.get("error"):
                                yield sse({"type": "error", "error": pkt["error"]})
                                return

                            msg = pkt.get("message") or {}

                            # Handle structured thinking field (Qwen3/Qwen3.5/DeepSeek in modern Ollama)
                            if msg.get("thinking"):
                                assistant_thinking += msg["thinking"]
                                yield sse({"type": "thinking", "delta": msg["thinking"]})

                            if msg.get("tool_calls"):
                                collected_tool_calls.extend(msg["tool_calls"])

                            token = msg.get("content") or ""
                            if token:
                                assistant_content += token
                                # Route inline <think>...</think> tags cleanly into thinking channel too
                                if "<think>" in token:
                                    in_think_tag = True
                                if in_think_tag:
                                    clean = token.replace("<think>", "").replace("</think>", "")
                                    if clean:
                                        yield sse({"type": "thinking", "delta": clean})
                                    if "</think>" in token:
                                        in_think_tag = False
                                else:
                                    yield sse({"type": "token", "delta": token})

                            if pkt.get("done"):
                                yield sse({
                                    "type": "metrics",
                                    "eval_count": pkt.get("eval_count", 0),
                                    "eval_duration": pkt.get("eval_duration", 0),
                                })
            except httpx.HTTPError as exc:
                yield sse({"type": "error", "error": f"Connection error: {exc}"})
                return

            # Strip inline <think> tags for history & check fallback XML/bare-JSON tool calls
            clean_reply = re.sub(r"<think>[\s\S]*?</think>", "", assistant_content, flags=re.IGNORECASE).strip()
            if agent_mode and not collected_tool_calls:
                fb_calls, clean_reply = _extract_fallback_tool_calls(clean_reply)
                if fb_calls:
                    collected_tool_calls = fb_calls

            assistant_msg: Dict[str, Any] = {"role": "assistant", "content": clean_reply}
            if collected_tool_calls:
                assistant_msg["tool_calls"] = collected_tool_calls
            working_messages.append(assistant_msg)

            if not collected_tool_calls or not agent_mode:
                break

            # Execute every requested tool sequentially and feed results back to model
            for tc in collected_tool_calls:
                fn = tc.get("function") or {}
                tool_name = fn.get("name", "")
                raw_args = fn.get("arguments", {})
                if isinstance(raw_args, str):
                    try:
                        tool_args = json.loads(raw_args)
                    except Exception:
                        tool_args = {}
                else:
                    tool_args = raw_args or {}

                yield sse({"type": "tool_call", "name": tool_name, "arguments": tool_args})
                result = await execute_tool(workspace, tool_name, tool_args)
                yield sse({"type": "tool_result", "name": tool_name, "result": result})

                # Highlight created/downloaded files as artifacts in the UI
                if tool_name in ("write_file", "download_file") and result.get("path") and not result.get("error"):
                    yield sse({"type": "artifact", "path": result["path"], "name": Path(result["path"]).name})

                working_messages.append({
                    "role": "tool",
                    "content": json.dumps(result, ensure_ascii=False)[:6500],
                })

        yield sse({"type": "done"})
