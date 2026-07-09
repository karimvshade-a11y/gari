"""GARI LLM client — Ollama on localhost, single hot model (design §3).

keep_alive=-1 pins qwen2.5:7b in RAM: no model swapping on CPU.
Everything degrades gracefully when Ollama is not running — GARI's
deterministic features never depend on the LLM being alive.
"""
from __future__ import annotations
import json
import urllib.request
import urllib.error

OLLAMA = "http://127.0.0.1:11434"
MODEL = "qwen2.5:7b-instruct-q4_K_M"


class LLM:
    def __init__(self, base_url: str = OLLAMA, model: str = MODEL):
        self.base = base_url.rstrip("/")
        self.model = model
        self._available: bool | None = None

    def available(self) -> bool:
        if self._available is None:
            try:
                with urllib.request.urlopen(self.base + "/api/tags", timeout=1.5):
                    self._available = True
            except Exception:
                self._available = False
        return self._available

    def complete(self, prompt: str, system: str = "", max_tokens: int = 600,
                 temperature: float = 0.2) -> str:
        body = json.dumps({
            "model": self.model, "prompt": prompt, "system": system,
            "stream": False, "keep_alive": -1,
            "options": {"num_predict": max_tokens, "temperature": temperature},
        }).encode()
        req = urllib.request.Request(self.base + "/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read())["response"]
        except Exception as e:
            self._available = None
            return f"[LLM unavailable: {e}]"

    def stream(self, prompt: str, system: str = "", max_tokens: int = 900,
               temperature: float = 0.2):
        """Yields text chunks."""
        body = json.dumps({
            "model": self.model, "prompt": prompt, "system": system,
            "stream": True, "keep_alive": -1,
            "options": {"num_predict": max_tokens, "temperature": temperature},
        }).encode()
        req = urllib.request.Request(self.base + "/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                for line in r:
                    if line.strip():
                        chunk = json.loads(line)
                        if chunk.get("response"):
                            yield chunk["response"]
                        if chunk.get("done"):
                            break
        except Exception as e:
            self._available = None
            yield f"[LLM unavailable: {e}]"
