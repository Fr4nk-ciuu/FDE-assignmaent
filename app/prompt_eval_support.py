"""评测辅助：探测本地 Ollama 是否已拉取指定模型。"""

from __future__ import annotations

from app.adapters.ollama_client import OllamaClient


def ollama_available(model: str, base_url: str = "http://127.0.0.1:11434") -> bool:
    client = OllamaClient(base_url, model, 0.1, 16, 2)
    return client.model_available(timeout=2)
