"""Unit and Starlette integration tests for Axon AI Studio."""

import asyncio
import json
import os
import py_compile
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient

LAB_ROOT = Path(__file__).resolve().parent.parent
if str(LAB_ROOT) not in sys.path:
    sys.path.insert(0, str(LAB_ROOT))

import agent_engine       # noqa: E402
import connectors_engine  # noqa: E402
import memory_engine      # noqa: E402
import tools_engine       # noqa: E402
import web_server         # noqa: E402


class TestAxonStudio(unittest.TestCase):
    """Verify tools, skills discovery, prompt compaction, server routes, and compilation."""

    def test_curated_skills_loaded(self) -> None:
        skills = tools_engine.list_skills()
        slugs = {s["slug"] for s in skills}
        expected = {
            "karpathy-guidelines",
            "systematic-debugging",
            "writing-plans",
            "tdd-verification",
            "security-audit",
            "avoid-ai-writing",
            "caveman-concise",
            "ai-ml-research",
            "deep-web-research",
            "python-project-builder",
            "odysseus-deep-research",
            "local-rig-optimizer",
            "memory-workflows",
            "api-connector-builder",
            "data-analysis-python",
            "git-workflow",
            "tool-routing-playbook",
            "windows-powershell",
        }
        self.assertTrue(expected.issubset(slugs), f"Missing skills: {expected - slugs}")
        for slug in expected:
            res = tools_engine.read_skill(slug)
            self.assertIn("content", res)
            self.assertGreater(len(res["content"]), 80)

    def test_find_symbols_and_cli_compaction(self) -> None:
        res = tools_engine.find_symbols(LAB_ROOT, str(LAB_ROOT / "agent_engine.py"))
        names = {s["name"] for s in res.get("symbols", [])}
        self.assertIn("build_system_prompt", names)
        self.assertIn("stream_agent_chat", names)

        big = "\n".join(f"line {i} verbose log output" for i in range(400))
        compact = tools_engine._compact_cli_output(big, limit=600)
        self.assertLessEqual(len(compact), 650)
        self.assertIn("omitted for context efficiency", compact)

    def test_prompt_and_history_compaction(self) -> None:
        prompt = agent_engine.build_system_prompt("autonomous", LAB_ROOT / "workspace", True)
        self.assertIn("karpathy-guidelines", prompt)
        self.assertIn("find_symbols", prompt)

        msgs = [{"role": "system", "content": "sys"}]
        for i in range(5):
            msgs.append({"role": "tool", "content": f"tool_{i}_" + ("x" * 1500)})
        pruned = agent_engine._prune_stale_tool_outputs(msgs, keep_recent=3)
        self.assertIn("prior tool output compacted", pruned[1]["content"])
        self.assertIn("prior tool output compacted", pruned[2]["content"])
        self.assertEqual(len(pruned[3]["content"]), 1507)
        self.assertEqual(len(pruned[5]["content"]), 1507)

    def test_zero_flash_launcher_and_nvml(self) -> None:
        launcher_src = (LAB_ROOT / "launch_studio.pyw").read_text(encoding="utf-8")
        self.assertNotIn("NO_WIN | DETACHED", launcher_src)
        self.assertIn("creationflags=NO_WIN", launcher_src)
        self.assertIn("STARTF_USESHOWWINDOW", launcher_src)

        kw = tools_engine.hidden_subprocess_kwargs()
        if os.name == "nt":
            self.assertEqual(kw["creationflags"], 0x08000000)
            self.assertEqual(kw["startupinfo"].wShowWindow, 0)

        gpus = tools_engine.query_gpu_nvml()
        self.assertGreaterEqual(len(gpus), 1)
        self.assertIn("MiB", gpus[0]["vram_total"])

    def test_thinking_trap_and_search_loop_synthesis(self) -> None:
        calls: list[dict] = []

        async def fake_turn(client, model, prompt_messages, options, tools_payload, use_think_field, think, agent_mode):
            calls.append({"tools": tools_payload is not None, "len": len(prompt_messages)})
            if len(calls) == 1:
                tc = [{"function": {"name": "web_search", "arguments": {"query": "test loop"}}}]
                yield ("_result", {"had_error": False, "use_think_field": True, "clean_reply": "", "assistant_thinking": "Searching", "tool_calls": tc})
            elif len(calls) == 2 and tools_payload is not None:
                # Simulate Ollama post-tool thinking-only trap + duplicate search call variant
                tc = [{"function": {"name": "web_search", "arguments": {"query": "test loop"}}}]
                yield ("_result", {"had_error": False, "use_think_field": True, "clean_reply": "", "assistant_thinking": "Trapped", "tool_calls": tc})
            else:
                yield ("sse", json.dumps({"type": "token", "delta": "Synthesized answer"}) + "\n")
                yield ("_result", {"had_error": False, "use_think_field": True, "clean_reply": "Synthesized answer", "assistant_thinking": "", "tool_calls": []})

        async def fake_exec(ws, name, args):
            return {"query": args.get("query", ""), "count": 0, "results": []}

        async def run_scenario():
            events = []
            with patch.object(agent_engine, "_stream_ollama_turn", side_effect=fake_turn), \
                 patch.object(agent_engine, "execute_tool", side_effect=fake_exec):
                async for line in agent_engine.stream_agent_chat(
                    model="huihui_ai/qwen3.5-abliterated:9b",
                    messages=[{"role": "user", "content": "find test loop"}],
                    workspace=LAB_ROOT / "workspace",
                ):
                    events.append(json.loads(line))
            return events

        out = asyncio.run(run_scenario())
        tokens = "".join(e["delta"] for e in out if e.get("type") == "token")
        tool_calls = [e for e in out if e.get("type") == "tool_call"]
        self.assertEqual(tokens, "Synthesized answer")
        self.assertEqual(len(tool_calls), 1)
        self.assertFalse(calls[-1]["tools"])

    def test_token_budget_compaction_fits_8k_with_tools(self) -> None:
        msgs = [{"role": "system", "content": agent_engine.build_system_prompt("autonomous", LAB_ROOT / "workspace", True)}]
        # Simulate a heavy multi-turn session with huge tool results (well over 8192 tokens raw)
        for i in range(6):
            msgs.append({"role": "user", "content": f"Question {i}: " + ("context " * 120)})
            msgs.append({
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "web_search", "arguments": {"query": f"q{i}"}}}],
            })
            msgs.append({"role": "tool", "content": f"result_{i}_" + ("x" * 6000)})
            msgs.append({"role": "assistant", "content": f"Answer {i}: " + ("details " * 120)})
        msgs.append({"role": "user", "content": "Final question: summarize everything concisely."})

        raw_toks = sum(agent_engine._msg_tokens(m) for m in msgs) + agent_engine._estimate_tokens(
            json.dumps(tools_engine.TOOL_SCHEMAS, ensure_ascii=False)
        )
        self.assertGreater(raw_toks, 8192)

        compacted = agent_engine._compact_messages_to_budget(msgs, num_ctx=8192, tools_payload=tools_engine.TOOL_SCHEMAS)
        compacted_toks = sum(agent_engine._msg_tokens(m) for m in compacted) + agent_engine._estimate_tokens(
            json.dumps(tools_engine.TOOL_SCHEMAS, ensure_ascii=False)
        )
        self.assertLess(compacted_toks, 8192)
        self.assertEqual(compacted[0]["role"], "system")
        self.assertIn("Final question", compacted[-1]["content"])

    def test_memory_and_cookbook_and_git_tool(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = memory_engine.MemoryStore(Path(td) / "test_mem.db")
            saved = store.remember("gpu_rig", "RTX 4050 6GB VRAM", "rig")
            self.assertEqual(saved["status"], "saved")
            updated = store.remember("gpu_rig", "RTX 4050 6GB Laptop GPU", "rig")
            self.assertEqual(updated["status"], "updated")
            hits = store.recall("4050")
            self.assertEqual(len(hits), 1)
            self.assertIn("Laptop GPU", hits[0]["content"])
            ctx = store.format_prompt_context("4050")
            self.assertIn("Persistent User Memory", ctx)
            deleted = store.forget(hits[0]["id"])
            self.assertEqual(deleted["status"], "deleted")

        cb = connectors_engine.build_cookbook(
            [{"name": "NVIDIA GeForce RTX 4050 Laptop GPU", "vram_total": "6141 MiB", "vram_free": "5600 MiB"}],
            ["huihui_ai/qwen3.5-abliterated:4b"],
        )
        self.assertEqual(cb["rig"]["vram_total_gb"], 6.0)
        q4 = next(m for m in cb["models"] if m["tag"] == "huihui_ai/qwen3.5-abliterated:4b")
        self.assertTrue(q4["installed"])
        self.assertEqual(q4["fit"], "100% GPU")

        gs = tools_engine.git_status(LAB_ROOT)
        self.assertTrue(gs.get("is_git_repo"))

    def test_starlette_endpoints_and_compile(self) -> None:
        client = TestClient(web_server.app)
        self.assertEqual(client.get("/").status_code, 200)
        st_resp = client.get("/api/status")
        self.assertEqual(st_resp.status_code, 200)
        self.assertIn("gpu", st_resp.json())
        cb_resp = client.get("/api/cookbook")
        self.assertEqual(cb_resp.status_code, 200)
        self.assertIn("models", cb_resp.json())
        self.assertEqual(client.get("/api/memory").status_code, 200)
        self.assertEqual(client.get("/api/connectors").status_code, 200)
        sk_resp = client.get("/api/skills")
        self.assertEqual(sk_resp.status_code, 200)
        self.assertGreaterEqual(len(sk_resp.json().get("skills", [])), 18)

        # Verify workspace file delete succeeds inside workspace and rejects traversal outside it
        ws: Path = web_server.STATE["workspace"]
        tmp_file = ws / "_axon_delete_test.tmp"
        tmp_file.write_text("temp", encoding="utf-8")
        del_ok = client.post("/api/files/delete", json={"path": str(tmp_file)})
        self.assertEqual(del_ok.status_code, 200)
        self.assertFalse(tmp_file.exists())

        del_bad = client.post("/api/files/delete", json={"path": str(LAB_ROOT / "README.md")})
        self.assertEqual(del_bad.status_code, 403)

        for fname in (
            "agent_engine.py",
            "connectors_engine.py",
            "memory_engine.py",
            "tools_engine.py",
            "web_server.py",
            "agent_executor.py",
            "launch_studio.pyw",
        ):
            py_compile.compile(str(LAB_ROOT / fname), doraise=True)


if __name__ == "__main__":
    unittest.main()
