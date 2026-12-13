"""LLM provider switch: gemini (hosted) | ollama (local) | mock (no AI, for tests/demo without a key).

The model only ever returns JSON matching a schema. It has no tools and no write access (PRD §15.3 LLM06).
"""
from __future__ import annotations

import base64
import json
import time
from typing import Protocol

import httpx

from .config import Settings, get_settings


class LLMUnavailable(Exception):
    """Provider not configured, rate-limited or down. Callers fail closed."""


class LLM(Protocol):
    name: str
    accepts_pdf: bool

    def json(self, system: str, prompt: str, schema: dict, file: bytes | None = None,
             mime: str | None = None) -> dict: ...


class GeminiLLM:
    accepts_pdf = True

    def __init__(self, s: Settings):
        if not s.gemini_api_key:
            raise LLMUnavailable("GEMINI_API_KEY is not set")
        from google import genai

        self._genai = genai
        self.client = genai.Client(api_key=s.gemini_api_key)
        self.model = s.gemini_model
        self.name = s.gemini_model

    def json(self, system, prompt, schema, file=None, mime=None):
        from google.genai import types

        parts = []
        if file is not None:
            parts.append(types.Part.from_bytes(data=file, mime_type=mime))
        parts.append(prompt)
        cfg = types.GenerateContentConfig(system_instruction=system, temperature=0,
                                          response_mime_type="application/json", response_json_schema=schema)
        last: Exception | None = None
        for attempt in range(3):  # retry with backoff on quota / transient errors (PRD §16)
            try:
                resp = self.client.models.generate_content(model=self.model, contents=parts, config=cfg)
                return json.loads(resp.text)
            except json.JSONDecodeError as e:
                raise ValueError("model returned invalid JSON") from e
            except Exception as e:  # noqa: BLE001
                last = e
                code = getattr(e, "code", None) or getattr(e, "status_code", None)
                if code in (429, 500, 503) and attempt < 2:
                    time.sleep(2 ** attempt * 2)
                    continue
                break
        raise LLMUnavailable(f"Gemini request failed: {type(last).__name__}")


class OllamaLLM:
    accepts_pdf = False

    def __init__(self, s: Settings):
        self.host = s.ollama_host.rstrip("/")
        self.model = s.ollama_model
        self.name = f"ollama:{s.ollama_model}"

    def json(self, system, prompt, schema, file=None, mime=None):
        user = {"role": "user", "content": prompt}
        if file is not None:
            user["images"] = [base64.b64encode(file).decode()]
        body = {"model": self.model, "stream": False, "format": schema, "options": {"temperature": 0},
                "messages": [{"role": "system", "content": system}, user]}
        try:
            r = httpx.post(f"{self.host}/api/chat", json=body, timeout=120)
            r.raise_for_status()
            return json.loads(r.json()["message"]["content"])
        except json.JSONDecodeError as e:
            raise ValueError("model returned invalid JSON") from e
        except Exception as e:  # noqa: BLE001
            raise LLMUnavailable(f"Ollama request failed: {type(e).__name__}") from e


class MockLLM:
    """No AI. Receipts come back as 'unreadable' so the user enters values by hand."""

    accepts_pdf = True
    name = "mock"

    def json(self, system, prompt, schema, file=None, mime=None):
        raise LLMUnavailable("No AI provider configured")


def get_llm(s: Settings | None = None) -> LLM:
    s = s or get_settings()
    if s.llm_provider == "gemini":
        return GeminiLLM(s)
    if s.llm_provider == "ollama":
        return OllamaLLM(s)
    return MockLLM()
