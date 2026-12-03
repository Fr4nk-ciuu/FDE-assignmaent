"""评测辅助：探测本地 Ollama 是否已拉取指定模型。"""

from __future__ import annotations

from app.adapters.ollama_client import OllamaClient


def ollama_available(model: str, base_url: str = "http://127.0.0.1:11434") -> bool:
    client = OllamaClient(base_url, model, 0.1, 16, 2)
    if not client.ping():
        return False
    import json
    import urllib.request

    try:
        with urllib.request.urlopen(f"{base_url}/api/tags", timeout=2) as r:
            names = {m.get("name") for m in json.loads(r.read()).get("models", [])}
    except Exception:  # noqa: BLE001
        return False
    return any(n == model or (n or "").split(":")[0] == model.split(":")[0] for n in names)
