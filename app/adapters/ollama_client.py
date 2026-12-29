"""本地模型适配器：只走 127.0.0.1 的 Ollama /api/chat，超时或异常一律抛 ModelUnavailable。

不引入 LangChain / openai SDK：编排只有几个函数，自写更可控可测（技术方案 3.3）。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from app.common.errors import ModelUnavailable


class OllamaClient:
    def __init__(self, base_url: str, model: str, temperature: float, max_tokens: int, timeout_s: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s

    # ---------- 探活 ----------
    def ping(self, timeout: float = 1.5) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=timeout) as resp:
                return resp.status == 200
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def model_available(self, timeout: float = 1.5) -> bool:
        """同时检查服务连通性和指定模型；不能用同名不同 tag 的模型冒充。"""
        try:
            with urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=timeout) as resp:
                if resp.status != 200:
                    return False
                models = json.loads(resp.read().decode("utf-8")).get("models", [])
            names = {m.get("name") for m in models if isinstance(m, dict)}
            expected = self.model if ":" in self.model else f"{self.model}:latest"
            return self.model in names or expected in names
        except (urllib.error.URLError, OSError, ValueError, TypeError):
            return False

    # ---------- 对话 ----------
    def chat(self, system: str, user: str, timeout_s: float | None = None, json_mode: bool = False) -> str:
        """返回模型原文。任何失败（连接 / 超时 / 非 200）都转成 ModelUnavailable。"""
        payload: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "options": {"temperature": self.temperature, "top_p": 0.9, "num_predict": self.max_tokens},
        }
        if json_mode:
            payload["format"] = "json"
        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s or self.timeout_s) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise ModelUnavailable(f"模型调用失败: {type(exc).__name__}") from exc
        if resp.status != 200:
            raise ModelUnavailable(f"模型返回 HTTP {resp.status}")
        content = (body.get("message") or {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise ModelUnavailable("模型返回空内容")
        return content.strip()


def extract_json(text: str) -> Any:
    """容忍模型在 JSON 外包一层 ```json 代码块；解析失败抛 ModelUnavailable。"""
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t.split("\n", 1)[1] if "\n" in t else t
    try:
        return json.loads(t.strip())
    except json.JSONDecodeError as exc:
        raise ModelUnavailable("模型输出不是合法 JSON") from exc
