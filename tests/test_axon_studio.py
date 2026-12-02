"""Unit and Starlette integration tests for Axon AI Studio."""

import os
import py_compile
import sys
import unittest
from pathlib import Path

from starlette.testclient import TestClient

LAB_ROOT = Path(__file__).resolve().parent.parent
if str(LAB_ROOT) not in sys.path:
    sys.path.insert(0, str(LAB_ROOT))

import agent_engine  # noqa: E402
import tools_engine  # noqa: E402
import web_server    # noqa: E402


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

    def test_starlette_endpoints_and_compile(self) -> None:
        client = TestClient(web_server.app)
        self.assertEqual(client.get("/").status_code, 200)
        st_resp = client.get("/api/status")
        self.assertEqual(st_resp.status_code, 200)
        self.assertIn("gpu", st_resp.json())
        sk_resp = client.get("/api/skills")
        self.assertEqual(sk_resp.status_code, 200)
        self.assertGreaterEqual(len(sk_resp.json().get("skills", [])), 10)

        for fname in ("agent_engine.py", "tools_engine.py", "web_server.py", "agent_executor.py", "launch_studio.pyw"):
            py_compile.compile(str(LAB_ROOT / fname), doraise=True)


if __name__ == "__main__":
    unittest.main()
