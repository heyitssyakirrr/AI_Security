"""A small client for an OpenAI-compatible chat endpoint (Lemonade on The Box; LM Studio also works).

Thinking (Qwen 3.5) is switched per call:
  LLM_THINKING_SWITCH=fields  -> chat_template_kwargs.enable_thinking (+ Lemonade's enable_thinking), as in IDES
  LLM_THINKING_SWITCH=tags    -> "/think" or "/no_think" at the end of the user message (Qwen 3 on LM Studio)
  LLM_THINKING_SWITCH=none    -> nothing sent
"""

from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from app.config import Settings

THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)


@dataclass
class Reply:
    text: str  # the answer without any thinking
    seconds: float
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str


class LlmError(RuntimeError):
    pass


class LlmClient:
    def __init__(self, s: Settings) -> None:
        self.s = s
        handlers = [] if s.llm_use_proxy else [urllib.request.ProxyHandler({})]
        self._opener = urllib.request.build_opener(*handlers)

    def chat(self, system: str, user: str, *, think: bool, schema: dict | None, max_tokens: int) -> Reply:
        s = self.s
        if s.llm_thinking_switch == "tags":
            user = f"{user}\n{'/think' if think else '/no_think'}"
        body: dict = {
            "model": s.llm_model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.6 if think else 0.0,  # Qwen advises against greedy decoding while thinking
            "max_tokens": max_tokens,
            "stream": False,
        }
        if s.llm_thinking_switch == "fields":
            body["chat_template_kwargs"] = {"enable_thinking": think}
            body["enable_thinking"] = think
        if schema is not None and s.llm_json_schema:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "verdict", "strict": True, "schema": schema},
            }
        headers = {"Content-Type": "application/json"}
        if s.llm_api_key:
            headers["Authorization"] = f"Bearer {s.llm_api_key}"
        request = urllib.request.Request(s.chat_url, json.dumps(body).encode("utf-8"), headers, method="POST")
        started = time.monotonic()
        try:
            with self._opener.open(request, timeout=s.llm_timeout_seconds) as response:
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:300]
            raise LlmError(f"HTTP {error.code} from the LLM: {detail}") from error
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as error:
            raise LlmError(f"LLM not reachable at {s.chat_url}: {error}") from error
        took = time.monotonic() - started
        try:
            data = json.loads(raw)
        except ValueError as error:
            raise LlmError(f"the LLM did not send JSON: {raw[:200]!r}") from error
        try:
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError) as error:
            raise LlmError(f"unexpected LLM response: {str(data)[:300]}") from error
        usage = data.get("usage") or {}
        return Reply(
            text=THINK_BLOCK.sub("", text).split("</think>")[-1].strip(),
            seconds=took,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            finish_reason=str(choice.get("finish_reason") or ""),
        )

    def ping(self) -> None:
        """A tiny call, so a wrong address or model fails in seconds, not after the first card."""
        self.chat("Reply with OK.", "OK?", think=False, schema=None, max_tokens=5)
