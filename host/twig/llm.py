"""Minimal chat-completions client (Sarvam by default, any OpenAI-compatible
endpoint via TWIG_LLM_URL). The key is read from SARVAM_API_KEY (sent as
api-subscription-key) or TWIG_LLM_KEY (sent as a Bearer token); in managed
environments a proxy may inject credentials instead."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Protocol


class LLM(Protocol):
    name: str
    def complete(self, system: str, user: str) -> str: ...


class LLMError(RuntimeError):
    pass


class ChatLLM:
    def __init__(self, url: str | None = None, model: str | None = None, timeout: float = 120.0):
        self.url = url or os.environ.get("TWIG_LLM_URL", "https://api.sarvam.ai/v1/chat/completions")
        self.model = model or os.environ.get("TWIG_LLM_MODEL", "sarvam-105b")
        self.timeout = timeout
        self.name = self.model
        self.usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}

    def complete(self, system: str, user: str) -> str:
        body = {"model": self.model, "temperature": 0.2, "max_tokens": 4000,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if "sarvam.ai" in self.url:
            body["reasoning_effort"] = os.environ.get("TWIG_LLM_REASONING", "low")
        headers = {"Content-Type": "application/json"}
        if os.environ.get("SARVAM_API_KEY"):
            headers["api-subscription-key"] = os.environ["SARVAM_API_KEY"]
        elif os.environ.get("TWIG_LLM_KEY"):
            headers["Authorization"] = "Bearer " + os.environ["TWIG_LLM_KEY"]
        req = urllib.request.Request(self.url, json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            raise LLMError(f"LLM HTTP {e.code}: {e.read()[:300]!r}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            raise LLMError(f"LLM unreachable: {e}") from None
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"unexpected LLM response: {str(data)[:300]}") from None
        u = data.get("usage") or {}
        self.usage["calls"] += 1
        self.usage["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
        self.usage["completion_tokens"] += int(u.get("completion_tokens") or 0)
        if not content:
            raise LLMError("LLM returned no content (reasoning budget exhausted?)")
        return content.strip()


def extract_json(text: str) -> dict:
    """First JSON object in a model reply (tolerates fences and prose)."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    raise LLMError("no JSON object in model reply")
