"""Streaming chat completions with fallback across free-tier models.

Gemini and Groq both speak the OpenAI wire format. Each model has its own daily quota, so when
one is exhausted the next in the chain takes over.
"""

import json
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..config import get_settings

log = logging.getLogger("twiggy.llm")


class LLMUnavailable(Exception):
    """No configured model could answer."""


@dataclass(frozen=True)
class Model:
    provider: str
    name: str
    base_url: str
    api_key: str


@dataclass
class Completion:
    text: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""


# Models that recently failed are skipped until this time, so each message does not wait on them.
_resting: dict[str, float] = {}


def model_chain() -> list[Model]:
    s = get_settings()
    chain = []
    if s.gemini_api_key:
        chain += [
            Model("gemini", m.strip(), s.gemini_base_url, s.gemini_api_key)
            for m in s.gemini_models.split(",")
            if m.strip()
        ]
    if s.groq_api_key:
        chain.append(Model("groq", s.groq_model, s.groq_base_url, s.groq_api_key))
    return chain


def _messages_for(model: Model, messages: list[dict]) -> list[dict]:
    """Gemini needs the thought signature it attached to a tool call sent back. Other providers reject the field."""
    prepared = []
    for message in messages:
        if message.get("tool_calls"):
            calls = []
            for call in message["tool_calls"]:
                call = dict(call)
                if model.provider != "gemini":
                    call.pop("extra_content", None)
                elif "extra_content" not in call:
                    # Documented placeholder for calls that were made by a different model.
                    call["extra_content"] = {"google": {"thought_signature": "skip_thought_signature_validator"}}
                calls.append(call)
            message = {**message, "tool_calls": calls}
        prepared.append(message)
    return prepared


async def _stream(
    http: httpx.AsyncClient, model: Model, messages: list[dict], tools: list[dict]
) -> AsyncIterator[str | Completion]:
    body: dict[str, Any] = {
        "model": model.name,
        "messages": _messages_for(model, messages),
        "temperature": 0.2,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools:
        body["tools"] = tools
    result = Completion(model=model.name)
    calls: dict[int, dict[str, Any]] = {}
    headers = {"Authorization": f"Bearer {model.api_key}"}
    async with http.stream("POST", f"{model.base_url}/chat/completions", json=body, headers=headers) as response:
        if response.status_code != 200:
            detail = (await response.aread()).decode(errors="replace")[:300]
            raise httpx.HTTPStatusError(f"{response.status_code} {detail}", request=response.request, response=response)
        async for line in response.aiter_lines():
            if not line.startswith("data:") or line[5:].strip() in ("", "[DONE]"):
                continue
            chunk = json.loads(line[5:])
            if usage := chunk.get("usage"):
                result.input_tokens = usage.get("prompt_tokens") or 0
                # Thinking tokens are billed as output, and total_tokens includes them.
                total = usage.get("total_tokens") or 0
                result.output_tokens = max(usage.get("completion_tokens") or 0, total - result.input_tokens)
            if not chunk.get("choices"):
                continue
            delta = chunk["choices"][0].get("delta") or {}
            if text := delta.get("content"):
                result.text += text
                yield text
            for part in delta.get("tool_calls") or []:
                # Gemini sends whole calls and can omit the index. OpenAI-style servers send fragments.
                index = part.get("index")
                if index is None or (part.get("id") and index in calls and calls[index]["id"] != part["id"]):
                    index = len(calls)
                call = calls.setdefault(
                    index,
                    {
                        "id": part.get("id") or f"call_{index}",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    },
                )
                function = part.get("function") or {}
                call["function"]["name"] += function.get("name") or ""
                call["function"]["arguments"] += function.get("arguments") or ""
                if part.get("extra_content"):
                    call["extra_content"] = part["extra_content"]
    result.tool_calls = [calls[i] for i in sorted(calls)]
    yield result


async def complete(messages: list[dict], tools: list[dict]) -> AsyncIterator[str | Completion]:
    """Yield text pieces, then a final Completion. Moves to the next model if one fails before saying anything."""
    async with httpx.AsyncClient(timeout=get_settings().llm_timeout_seconds) as http:
        for model in model_chain():
            if _resting.get(model.name, 0) > time.monotonic():
                continue
            started = False
            try:
                async for piece in _stream(http, model, messages, tools):
                    if isinstance(piece, Completion) and not piece.text and not piece.tool_calls:
                        raise ValueError("empty completion")
                    started = True
                    yield piece
                return
            except (httpx.HTTPError, ValueError, KeyError) as error:
                status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else 0
                rest = {429: 45, 401: 600, 403: 600, 404: 600}.get(status, 10)
                _resting[model.name] = time.monotonic() + rest
                log.warning("%s failed, resting %ds: %s", model.name, rest, str(error)[:300])
                if started:
                    raise LLMUnavailable("The model stopped mid-reply") from error
    raise LLMUnavailable("No model is available")
