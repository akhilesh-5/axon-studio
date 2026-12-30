"""Native Ollama ReAct & Streaming Agent Engine (no external cloud dependencies)."""

import base64
import json
import os
import re
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx

from memory_engine import MEMORY
from tools_engine import TOOL_SCHEMAS, deep_research, execute_tool, list_skills, web_search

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


def build_system_prompt(
    role_key: str,
    workspace: Path,
    agent_mode: bool,
    unrestricted: bool = True,
    memory_query: str = "",
) -> str:
    """Assemble system prompt dynamically with workspace, persistent memory, and enabled skills."""
    base = ROLE_PROMPTS.get(role_key, ROLE_PROMPTS["autonomous"])
    enabled_skills = [s for s in list_skills() if s.get("enabled")]

    lines = [
        base,
        f"\nActive Workspace: {workspace}",
        "Files written or downloaded here appear directly in the user's Files sidebar for inspection or download.",
    ]

    if unrestricted:
        lines.append(
            "\nLocal Mode Directive: You are running privately on the user's own hardware. "
            "Be direct, candid, and non-preachy. Answer requests completely without lecturing, filler disclaimers, or unnecessary refusals."
        )

    mem_ctx = MEMORY.format_prompt_context(query=memory_query, limit=6)
    if mem_ctx:
        lines.append("\n" + mem_ctx)

    if enabled_skills and agent_mode:
        lines.append("\nAvailable Active Skills (call `read_skill` before using any skill whose description matches the task):")
        for sk in enabled_skills:
            lines.append(f"- {sk['slug']}: {sk['description']}")

    if agent_mode:
        lines.append(
            "\nExecution & Efficiency Discipline (CRITICAL):\n"
            "- For simple greetings or conversational messages needing no workspace/web data, respond directly without calling tools.\n"
            "- Never tell the user to run a command themselves or claim lack of system access—call tools directly.\n"
            "- Hardware/OS queries -> call `get_system_info()`.\n"
            "- Web queries -> run 1-3 focused `web_search` queries (or `deep_research` for multi-source synthesis), then synthesize a clear final answer—never repeat the same search.\n"
            "- Persistent memory -> call `remember_fact` when the user shares lasting preferences/projects; `recall_memory` to search earlier facts.\n"
            "- Locate before reading: use `search_files` / `find_symbols` first, then `read_file` on needed line ranges.\n"
            "- Git & APIs -> use `git_status` for repo checks and `http_request` for testing local/remote endpoints.\n"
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


def _estimate_tokens(text: str) -> int:
    """Conservative token estimate (3 chars/token) safe for JSON, URLs, and code."""
    if not text:
        return 0
    return max(1, (len(text) + 2) // 3)


def _msg_tokens(msg: Dict[str, Any]) -> int:
    total = _estimate_tokens(str(msg.get("content") or "")) + 6
    if msg.get("tool_calls"):
        total += _estimate_tokens(json.dumps(msg["tool_calls"], ensure_ascii=False))
    return total


def _truncate_text(text: str, limit: int, marker: str) -> str:
    if len(text) <= limit:
        return text
    if limit <= len(marker) + 20:
        return text[: max(1, limit)]
    head = int((limit - len(marker)) * 0.72)
    tail = max(0, limit - len(marker) - head)
    return text[:head] + marker + (text[-tail:] if tail else "")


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


def _compact_messages_to_budget(
    working_messages: List[Dict[str, Any]],
    num_ctx: int,
    tools_payload: Optional[List[Dict[str, Any]]] = None,
    aggressive: bool = False,
) -> List[Dict[str, Any]]:
    """Enforce an input token budget so Ollama never returns HTTP 400 context-overflow errors."""
    if not working_messages:
        return []

    ctx = max(2048, min(32768, int(num_ctx)))
    schema_tokens = _estimate_tokens(json.dumps(tools_payload, ensure_ascii=False)) if tools_payload else 0
    reserve = min(1400, max(512, ctx // 6)) if not aggressive else min(2048, max(768, ctx // 4))
    budget = max(900, ctx - schema_tokens - reserve)

    msgs = [dict(m) for m in _prune_stale_tool_outputs(working_messages, keep_recent=2 if aggressive else 3)]
    total_toks = sum(_msg_tokens(m) for m in msgs)
    if total_toks <= budget:
        return msgs

    # Pass 1: Compact older/large tool outputs while keeping structure intact
    tool_cap = 1100 if aggressive else 2200
    for idx, m in enumerate(msgs):
        if m.get("role") == "tool":
            raw = str(m.get("content") or "")
            if len(raw) > tool_cap:
                m["content"] = _truncate_text(raw, tool_cap, "\n...[compacted for context budget]...\n")
    total_toks = sum(_msg_tokens(m) for m in msgs)
    if total_toks <= budget:
        return msgs

    # Pass 2: Compact injected secondary system messages (e.g., large deep_research context)
    sys_cap = 1800 if aggressive else 3000
    for idx in range(1, len(msgs)):
        if msgs[idx].get("role") == "system":
            raw = str(msgs[idx].get("content") or "")
            if len(raw) > sys_cap:
                msgs[idx]["content"] = _truncate_text(raw, sys_cap, "\n...[research context compacted]...\n")
    total_toks = sum(_msg_tokens(m) for m in msgs)
    if total_toks <= budget:
        return msgs

    # Pass 3: Drop oldest non-system conversation turns cleanly (never orphan tool messages)
    last_user_idx = 0
    for idx in range(len(msgs) - 1, 0, -1):
        if msgs[idx].get("role") == "user":
            last_user_idx = idx
            break

    while total_toks > budget and last_user_idx > 1:
        drop_idx = 1
        while drop_idx < last_user_idx and msgs[drop_idx].get("role") == "system":
            drop_idx += 1
        if drop_idx >= last_user_idx:
            break
        dropped = msgs.pop(drop_idx)
        last_user_idx -= 1
        # Keep tool_call / tool pairs aligned when dropping an assistant tool_call turn
        if dropped.get("tool_calls"):
            while drop_idx < last_user_idx and msgs[drop_idx].get("role") == "tool":
                msgs.pop(drop_idx)
                last_user_idx -= 1
        total_toks = sum(_msg_tokens(m) for m in msgs)

    # Pass 4: Final safety squeeze on largest remaining tool/user payloads
    if total_toks > budget:
        for cap in (1000, 600, 350):
            for idx in range(1, len(msgs)):
                if msgs[idx].get("role") in ("tool", "system", "assistant"):
                    raw = str(msgs[idx].get("content") or "")
                    if len(raw) > cap:
                        msgs[idx]["content"] = _truncate_text(raw, cap, "\n...[compacted]...\n")
            total_toks = sum(_msg_tokens(m) for m in msgs)
            if total_toks <= budget:
                break

    if total_toks > budget and msgs and msgs[0].get("role") == "system":
        raw_sys = str(msgs[0].get("content") or "")
        if len(raw_sys) > 1200:
            msgs[0]["content"] = _truncate_text(raw_sys, 1200, "\n...[skills list compacted]...\n")

    return msgs


MAX_WEB_SEARCHES_PER_TURN = 4


def _parse_tool_args(raw_args: Any) -> Dict[str, Any]:
    """Decode tool call arguments safely whether delivered as dict or JSON string."""
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return raw_args if isinstance(raw_args, dict) else {}


async def _stream_ollama_turn(
    client: httpx.AsyncClient,
    model: str,
    prompt_messages: List[Dict[str, Any]],
    options: Dict[str, Any],
    tools_payload: Optional[List[Dict[str, Any]]],
    use_think_field: bool,
    think: bool,
    agent_mode: bool,
) -> AsyncGenerator[tuple[str, Any], None]:
    """Stream one Ollama chat turn, yielding ('sse', line) chunks and final ('_result', dict)."""
    def sse(payload: Dict[str, Any]) -> str:
        return json.dumps(payload, ensure_ascii=False) + "\n"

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

    for attempt in (0, 1):
        try:
            async with client.stream("POST", f"{OLLAMA_API_BASE}/api/chat", json=req_body) as resp:
                if resp.status_code == 400 and attempt == 0:
                    err_probe = (await resp.aread()).decode("utf-8", errors="replace")
                    err_low = err_probe.lower()
                    if "think" in req_body and "think" in err_low:
                        use_think_field = False
                        req_body.pop("think", None)
                        continue
                    if "exceeds the available context size" in err_low or "context" in err_low:
                        req_body["messages"] = _compact_messages_to_budget(
                            req_body["messages"],
                            int(options.get("num_ctx", 8192)),
                            tools_payload=req_body.get("tools"),
                            aggressive=True,
                        )
                        continue
                    yield ("sse", sse({"type": "error", "error": f"Ollama HTTP 400: {err_probe}"}))
                    yield ("_result", {"had_error": True, "use_think_field": use_think_field})
                    return

                if resp.status_code != 200:
                    err_body = (await resp.aread()).decode("utf-8", errors="replace")
                    yield ("sse", sse({"type": "error", "error": f"Ollama HTTP {resp.status_code}: {err_body}"}))
                    yield ("_result", {"had_error": True, "use_think_field": use_think_field})
                    return

                async for raw_line in resp.aiter_lines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        pkt = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    if pkt.get("error"):
                        yield ("sse", sse({"type": "error", "error": pkt["error"]}))
                        yield ("_result", {"had_error": True, "use_think_field": use_think_field})
                        return

                    msg = pkt.get("message") or {}
                    if msg.get("thinking"):
                        assistant_thinking += msg["thinking"]
                        yield ("sse", sse({"type": "thinking", "delta": msg["thinking"]}))

                    if msg.get("tool_calls"):
                        collected_tool_calls.extend(msg["tool_calls"])

                    token = msg.get("content") or ""
                    if token:
                        assistant_content += token
                        if "<think>" in token:
                            in_think_tag = True
                        if in_think_tag:
                            clean = token.replace("<think>", "").replace("</think>", "")
                            if clean:
                                assistant_thinking += clean
                                yield ("sse", sse({"type": "thinking", "delta": clean}))
                            if "</think>" in token:
                                in_think_tag = False
                        else:
                            yield ("sse", sse({"type": "token", "delta": token}))

                    if pkt.get("done"):
                        yield ("sse", sse({
                            "type": "metrics",
                            "eval_count": pkt.get("eval_count", 0),
                            "eval_duration": pkt.get("eval_duration", 0),
                        }))
                break
        except httpx.HTTPError as exc:
            yield ("sse", sse({"type": "error", "error": f"Connection error: {exc}"}))
            yield ("_result", {"had_error": True, "use_think_field": use_think_field})
            return

    clean_reply = re.sub(r"<think>[\s\S]*?(?:</think>|$)", "", assistant_content, flags=re.IGNORECASE).strip()
    if agent_mode and tools_payload is not None and not collected_tool_calls:
        fb_calls, clean_reply = _extract_fallback_tool_calls(clean_reply)
        if fb_calls:
            collected_tool_calls = fb_calls

    yield ("_result", {
        "had_error": False,
        "use_think_field": use_think_field,
        "clean_reply": clean_reply,
        "assistant_thinking": assistant_thinking.strip(),
        "tool_calls": collected_tool_calls,
    })


async def _stream_openai_compat_chat(
    client: httpx.AsyncClient,
    base_url: str,
    api_key: str,
    model: str,
    working_messages: List[Dict[str, Any]],
    temperature: float,
) -> AsyncGenerator[str, None]:
    """Stream chat from any OpenAI-compatible connector (LM Studio, llama.cpp, vLLM, OpenRouter)."""
    import time

    def sse(payload: Dict[str, Any]) -> str:
        return json.dumps(payload, ensure_ascii=False) + "\n"

    url = base_url.rstrip("/")
    chat_url = f"{url}/chat/completions" if url.endswith("/v1") else f"{url}/v1/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "messages": working_messages,
        "stream": True,
        "temperature": temperature,
    }
    t0 = time.perf_counter()
    tok_count = 0
    try:
        async with client.stream("POST", chat_url, json=payload, headers=headers) as resp:
            if resp.status_code != 200:
                err_body = (await resp.aread()).decode("utf-8", errors="replace")
                yield sse({"type": "error", "error": f"Connector HTTP {resp.status_code}: {err_body[:400]}"})
                return
            async for raw_line in resp.aiter_lines():
                line = raw_line.strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    pkt = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choice = (pkt.get("choices") or [{}])[0]
                delta = choice.get("delta") or {}
                if delta.get("reasoning_content"):
                    yield sse({"type": "thinking", "delta": delta["reasoning_content"]})
                if delta.get("content"):
                    tok_count += 1
                    yield sse({"type": "token", "delta": delta["content"]})
    except httpx.HTTPError as exc:
        yield sse({"type": "error", "error": f"Connector error: {exc}"})
        return
    elapsed_ns = max(1, int((time.perf_counter() - t0) * 1e9))
    yield sse({"type": "metrics", "eval_count": tok_count, "eval_duration": elapsed_ns})
    yield sse({"type": "done"})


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
    unrestricted: bool = True,
    deep_research_mode: bool = False,
    provider_base_url: str = "",
    provider_api_key: str = "",
) -> AsyncGenerator[str, None]:
    """Run streaming Ollama/OpenAI-compatible chat with memory, deep research, and tools."""

    def sse(payload: Dict[str, Any]) -> str:
        return json.dumps(payload, ensure_ascii=False) + "\n"

    last_user_text = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            last_user_text = str(m.get("content") or "").strip()
            break

    working_messages: List[Dict[str, Any]] = [
        {
            "role": "system",
            "content": build_system_prompt(
                role_key,
                workspace,
                agent_mode and not provider_base_url,
                unrestricted=unrestricted,
                memory_query=last_user_text[:200],
            ),
        }
    ]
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
        if imgs and not provider_base_url:
            entry["images"] = imgs
        working_messages.append(entry)

    if deep_research_mode and last_user_text:
        yield sse({"type": "tool_call", "name": "deep_research", "arguments": {"query": last_user_text[:180], "max_sources": 3}})
        dr = await deep_research(last_user_text[:180], max_sources=3)
        yield sse({"type": "tool_result", "name": "deep_research", "result": dr})
        if dr.get("sources"):
            ctx_lines = ["Deep Research Sources (cite these URLs directly in your final report):"]
            for idx, src in enumerate(dr["sources"], 1):
                ctx_lines.append(f"\n[{idx}] {src['title']} ({src['url']})\n{src['excerpt'][:1100]}")
            working_messages.append({"role": "system", "content": "\n".join(ctx_lines)})
    elif auto_web_search and last_user_text:
        yield sse({"type": "tool_call", "name": "web_search", "arguments": {"query": last_user_text[:180]}})
        sr = await web_search(last_user_text[:180], max_results=5)
        yield sse({"type": "tool_result", "name": "web_search", "result": sr})
        if sr.get("results"):
            ctx_lines = ["Live Web Search Context:"]
            for item in sr["results"]:
                ctx_lines.append(f"- {item['title']} ({item['url']}): {item['snippet']}")
            working_messages.append({"role": "system", "content": "\n".join(ctx_lines)})

    # Optional OpenAI-compatible external connector path (LM Studio, llama.cpp, vLLM, OpenRouter)
    if provider_base_url:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
            async for chunk in _stream_openai_compat_chat(
                client,
                provider_base_url,
                provider_api_key,
                model,
                working_messages,
                temperature=0.6 if think else 0.25,
            ):
                yield chunk
        return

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
        seen_calls: set[tuple[str, str]] = set()
        web_search_count = 0
        need_final_synthesis = False
        last_thinking = ""
        steps_limit = max_steps if agent_mode else 1

        for step in range(steps_limit):
            prompt_messages = _compact_messages_to_budget(working_messages, options["num_ctx"], tools_payload)
            turn_res: Dict[str, Any] = {}
            async for kind, payload in _stream_ollama_turn(
                client, model, prompt_messages, options, tools_payload, use_think_field, think, agent_mode
            ):
                if kind == "sse":
                    yield payload
                else:
                    turn_res = payload

            use_think_field = turn_res.get("use_think_field", use_think_field)
            if turn_res.get("had_error"):
                return

            clean_reply = turn_res.get("clean_reply", "")
            last_thinking = turn_res.get("assistant_thinking", "") or last_thinking
            collected_tool_calls = turn_res.get("tool_calls", [])

            assistant_msg: Dict[str, Any] = {"role": "assistant", "content": clean_reply}
            if collected_tool_calls:
                assistant_msg["tool_calls"] = collected_tool_calls
            working_messages.append(assistant_msg)

            if not collected_tool_calls or not agent_mode:
                if not clean_reply:
                    need_final_synthesis = True
                break

            loop_halted = False
            for tc in collected_tool_calls:
                fn = tc.get("function") or {}
                tool_name = fn.get("name", "")
                tool_args = _parse_tool_args(fn.get("arguments", {}))
                call_sig = (tool_name, json.dumps(tool_args, sort_keys=True, ensure_ascii=False))

                if call_sig in seen_calls or (tool_name == "web_search" and web_search_count >= MAX_WEB_SEARCHES_PER_TURN):
                    working_messages.append({
                        "role": "tool",
                        "content": json.dumps({
                            "note": "Duplicate tool call or search budget reached. Synthesize your final answer now using the tool outputs above."
                        }),
                    })
                    loop_halted = True
                    need_final_synthesis = True
                    break

                seen_calls.add(call_sig)
                if tool_name == "web_search":
                    web_search_count += 1

                yield sse({"type": "tool_call", "name": tool_name, "arguments": tool_args})
                result = await execute_tool(workspace, tool_name, tool_args)
                yield sse({"type": "tool_result", "name": tool_name, "result": result})

                if tool_name in ("write_file", "download_file") and result.get("path") and not result.get("error"):
                    yield sse({"type": "artifact", "path": result["path"], "name": Path(result["path"]).name})

                working_messages.append({
                    "role": "tool",
                    "content": json.dumps(result, ensure_ascii=False)[:3800],
                })

            if loop_halted or step == steps_limit - 1:
                need_final_synthesis = True
                break

        if need_final_synthesis:
            # Running a final pass with tools=None bypasses Ollama Qwen3.5's post-tool thinking-only trap
            synth_messages = _compact_messages_to_budget(
                working_messages + [{
                    "role": "system",
                    "content": "Synthesize and deliver your clear final response to the user now based on the conversation and tool results above.",
                }],
                options["num_ctx"],
                tools_payload=None,
            )
            synth_res: Dict[str, Any] = {}
            async for kind, payload in _stream_ollama_turn(
                client, model, synth_messages, options, None, use_think_field, think, False
            ):
                if kind == "sse":
                    yield payload
                else:
                    synth_res = payload

            if synth_res.get("had_error"):
                return

            final_reply = synth_res.get("clean_reply", "")
            fallback_thinking = synth_res.get("assistant_thinking", "") or last_thinking
            if not final_reply and fallback_thinking:
                yield sse({"type": "token", "delta": fallback_thinking})

        yield sse({"type": "done"})
