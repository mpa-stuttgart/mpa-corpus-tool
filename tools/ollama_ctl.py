"""Ops helper for Ollama instances (the main instance through the orchestrator proxy,
a batch instance through its own address).

Avoids the PowerShell/curl quoting for JSON bodies. Base URL via
MPA_OLLAMA_BASE or as the last argument (http://...).

  python tools/ollama_ctl.py ps
  python tools/ollama_ctl.py unload qwen3-vl:32b        # unload runner immediately
  python tools/ollama_ctl.py load qwen3-vl:32b 16384    # freshly load with num_ctx
  python tools/ollama_ctl.py pull qwen3.6:35b-a3b http://ollama-batch.example.org:11434
"""
from __future__ import annotations

import json
import sys
import urllib.request

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve()
                       .parents[1] / "python" / "app"))
from backend.services.llm import OLLAMA_BASE, OLLAMA_KEEP_ALIVE  # noqa: E402

# The last argument may be a base URL and overrides MPA_OLLAMA_BASE
BASE = OLLAMA_BASE
if len(sys.argv) > 1 and sys.argv[-1].startswith("http"):
    BASE = sys.argv.pop().rstrip("/")


def post(path: str, payload: dict, timeout: int = 600) -> dict:
    req = urllib.request.Request(BASE + path,
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def ps() -> None:
    with urllib.request.urlopen(BASE + "/api/ps", timeout=20) as r:
        models = json.loads(r.read()).get("models", [])
    if not models:
        print("(nothing loaded)")
    for m in models:
        spill = m["size"] - m["size_vram"]
        print(f"{m['name']}  ctx={m.get('context_length')}  "
              f"total={m['size'] / 2**30:.1f} GiB  vram={m['size_vram'] / 2**30:.1f} GiB"
              + (f"  CPU-SPILL={spill / 2**30:.1f} GiB!" if spill > 2**28 else "")
              + f"  expires={m.get('expires_at', '?')[:19]}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "ps"
    if cmd == "ps":
        ps()
    elif cmd == "unload":
        model = sys.argv[2]
        post("/api/generate", {"model": model, "keep_alive": 0}, timeout=120)
        print(f"{model} unloaded.")
        ps()
    elif cmd == "load":
        model = sys.argv[2]
        num_ctx = int(sys.argv[3]) if len(sys.argv) > 3 else 16384
        print(f"Loading {model} with num_ctx={num_ctx} (may take minutes)...")
        post("/api/chat", {"model": model, "messages": [],
                           "options": {"num_ctx": num_ctx},
                           "keep_alive": OLLAMA_KEEP_ALIVE})
        ps()
    elif cmd == "pull":
        model = sys.argv[2]
        print(f"Pulling {model} to {BASE} (~20+ GB, may take a while)...")
        result = post("/api/pull", {"model": model, "stream": False},
                      timeout=3600)
        print(result)
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
