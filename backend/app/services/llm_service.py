"""OpenAI-compatible chat client (OpenAI, Groq, Gemini's OpenAI endpoint, or a local Ollama/vLLM
server via OPENAI_BASE_URL). Returns None when no LLM is configured so callers can degrade gracefully.

Free tiers rate-limit each model separately, so LLM_MODEL may list several models
("openai/gpt-oss-120b,llama-3.3-70b-versatile"). A call that hits a rate limit moves on to the
next model; when every model is exhausted the caller gets None (or an exception from `complete`)
and falls back to its rule-based path.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Protocol

from app.core.config import get_settings

log = logging.getLogger(__name__)

# A model that returned 429 is skipped for this long, so one exhausted quota doesn't add a failed
# round trip to every request.
_COOLDOWN_SECONDS = 60.0


class LLM(Protocol):
    name: str

    def complete(self, system: str, user: str, temperature: float = 0.1) -> str: ...

    def complete_json(self, system: str, user: str, schema: dict, schema_name: str) -> dict | None: ...


class LLMUnavailable(RuntimeError):
    """Every configured model is rate-limited or failing."""


def _strip_fences(text: str) -> str:
    text = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return m.group(1) if m else text


class OpenAICompatibleLLM:
    def __init__(self):
        from openai import OpenAI

        s = get_settings()
        # bounded so a stuck server degrades to the extractive path instead of hanging requests
        self.client = OpenAI(api_key=s.openai_api_key or "not-needed", base_url=s.openai_base_url or None,
                             timeout=s.llm_timeout_seconds, max_retries=0)
        self.models = s.llm_models
        self.model = self.models[0]
        self.name = f"openai-compatible:{self.model}"
        self._cooldown: dict[str, float] = {}
        self._no_schema: set[str] = set()  # models that rejected strict json_schema
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ model rotation
    def _available(self) -> list[str]:
        now = time.monotonic()
        with self._lock:
            ready = [m for m in self.models if self._cooldown.get(m, 0) <= now]
        return ready or list(self.models)  # all cooling down: try them anyway

    def _rest(self, model: str) -> None:
        with self._lock:
            self._cooldown[model] = time.monotonic() + _COOLDOWN_SECONDS

    def _create(self, **kwargs):
        """Call the first available model; on a rate limit or a missing/unavailable model, try the next."""
        import openai

        last: Exception | None = None
        effort = get_settings().llm_reasoning_effort
        for model in self._available():
            extra = {"extra_body": {"reasoning_effort": effort}} if effort and "gpt-oss" in model else {}
            try:
                resp = self.client.chat.completions.create(model=model, **kwargs, **extra)
                self.name = f"openai-compatible:{model}"
                return resp, model
            except openai.RateLimitError as e:
                log.warning("LLM %s rate-limited; trying the next model", model)
                self._rest(model)
                last = e
            except openai.APIStatusError as e:
                if e.status_code in (404, 408, 409, 500, 502, 503, 504):
                    log.warning("LLM %s unavailable (%s); trying the next model", model, e.status_code)
                    self._rest(model)
                    last = e
                    continue
                raise
            except (openai.APIConnectionError, openai.APITimeoutError) as e:
                log.warning("LLM %s unreachable (%s); trying the next model", model, type(e).__name__)
                last = e
        raise LLMUnavailable(str(last) if last else "No LLM model available")

    # ------------------------------------------------------------------ public API
    def complete(self, system: str, user: str, temperature: float = 0.1) -> str:
        resp, _ = self._create(
            temperature=temperature,
            max_tokens=900,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        )
        return resp.choices[0].message.content or ""

    def complete_json(self, system: str, user: str, schema: dict, schema_name: str) -> dict | None:
        import openai

        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        strict = {"type": "json_schema", "json_schema": {"name": schema_name, "schema": schema, "strict": True}}
        try:
            resp = None
            if not all(m in self._no_schema for m in self._available()):
                try:
                    # grammar-constrained decoding can loop on whitespace; a cap guarantees termination
                    resp, _ = self._create(temperature=0, max_tokens=1500, messages=messages, response_format=strict)
                except openai.BadRequestError:
                    tried = self._available()  # takes the lock itself, so call it before locking
                    with self._lock:
                        self._no_schema.update(tried)
            if resp is None:
                # Many hosted models only support the older JSON mode: describe the schema in the
                # prompt instead and check the shape ourselves.
                hinted = [
                    {"role": "system", "content": system + "\n\nReply with ONE JSON object only, no prose, "
                                                           "matching this JSON schema:\n" + json.dumps(schema)},
                    {"role": "user", "content": user},
                ]
                resp, _ = self._create(temperature=0, max_tokens=1500, messages=hinted,
                                       response_format={"type": "json_object"})
            data = json.loads(_strip_fences(resp.choices[0].message.content or "{}"))
            if not isinstance(data, dict):
                return None
            missing = [k for k in schema.get("required", []) if k not in data]
            if missing:
                log.warning("LLM JSON missing fields %s; discarding", missing)
                return None
            return data
        except json.JSONDecodeError:
            log.warning("LLM returned malformed JSON; discarding")
            return None
        except Exception as e:  # network/provider/quota errors must not break teaching or ingestion
            log.warning("LLM structured call failed: %s", type(e).__name__)
            return None


_override: LLM | None = None
_instance: LLM | None = None


def get_llm() -> LLM | None:
    global _instance
    if _override is not None:
        return _override
    if not get_settings().llm_enabled:
        return None
    if _instance is None:
        _instance = OpenAICompatibleLLM()
    return _instance


def set_llm(llm: LLM | None) -> None:
    global _override
    _override = llm
