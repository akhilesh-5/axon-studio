import os
import sys

# Force UTF-8 encoding for Windows console
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["PYTHONUTF8"] = "1"

prompt = sys.argv[1] if len(sys.argv) > 1 else ""
model_name = sys.argv[2] if len(sys.argv) > 2 else "huihui_ai/qwen3.5-abliterated:9b"

if not prompt:
    print("[!] No task prompt provided.")
    sys.exit(1)

# Format model name for open-interpreter
if not model_name.startswith("ollama/"):
    clean_model = f"ollama/{model_name}"
else:
    clean_model = model_name

print(f"[*] Task: {prompt}", flush=True)
print(f"[*] Agent Model: {clean_model}", flush=True)
print("[*] Initializing Autonomous Execution Engine...", flush=True)

try:
    from interpreter import interpreter
    interpreter.llm.model = clean_model
    interpreter.llm.api_base = "http://127.0.0.1:11434"
    interpreter.auto_run = True

    seen_code = set()
    step_count = 0
    max_steps = 10

    for chunk in interpreter.chat(prompt, stream=True):
        if not isinstance(chunk, dict):
            continue
        content = chunk.get("content", "")
        chunk_type = chunk.get("type", "")

        if not content:
            continue

        if chunk_type == "code":
            if content not in seen_code:
                seen_code.add(content)
                step_count += 1
                lang = chunk.get("language", "code")
                print(f"\n[⚡ Executing {lang}]:\n{content}\n", flush=True)
            if step_count > max_steps:
                break
        elif chunk_type == "console":
            print(f"[Terminal Output]:\n{content}\n", flush=True)
        elif chunk_type == "message":
            print(content, end="", flush=True)

    print("\n\n[✔] Execution Complete.", flush=True)

except Exception as e:
    print(f"\n[!] Execution Error: {e}", flush=True)
