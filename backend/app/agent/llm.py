"""Thin Gemini / Groq tool-calling LLM client with timeouts and retry."""

import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import settings


@dataclass
class ToolCallSpec:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResult:
    text: str = ""
    tool_calls: list[ToolCallSpec] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0


class LLMError(RuntimeError):
    pass


# Approximate pricing per 1M tokens (USD) for eval cost estimates.
MODEL_PRICING_PER_M: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "llama-3.3-70b-versatile": (0.59, 0.79),
}


def estimate_cost_usd(model: str, tokens_in: int, tokens_out: int) -> float:
    p_in, p_out = MODEL_PRICING_PER_M.get(model, (0.20, 0.60))
    return round((tokens_in * p_in + tokens_out * p_out) / 1_000_000.0, 6)


def call_llm(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    *,
    system_prompt: str,
    timeout_s: float = 30.0,
    max_retries: int = 2,
) -> LLMResult:
    provider = settings.llm_provider.strip().lower()
    if provider == "groq":
        if not settings.groq_api_key:
            raise LLMError("GROQ_API_KEY is not configured in .env")
        return _call_groq(messages, tools, system_prompt, timeout_s, max_retries)
    if not settings.gemini_api_key:
        raise LLMError("GEMINI_API_KEY is not configured in .env")
    return _call_gemini(messages, tools, system_prompt, timeout_s, max_retries)


def _post_with_retry(url: str, *, headers: dict[str, str], payload: dict[str, Any], timeout_s: float, max_retries: int) -> dict:
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            with httpx.Client(timeout=timeout_s) as client:
                resp = client.post(url, headers=headers, json=payload)
            if resp.status_code == 429 or resp.status_code >= 500:
                last_exc = LLMError(f"LLM HTTP {resp.status_code}: {resp.text[:200]}")
                if attempt < max_retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise last_exc
            if resp.status_code >= 400:
                raise LLMError(f"LLM HTTP {resp.status_code}: {resp.text[:300]}")
            return resp.json()
        except httpx.TimeoutException as exc:
            last_exc = LLMError(f"LLM request timed out after {timeout_s}s")
            if attempt < max_retries:
                continue
            raise last_exc from exc
    raise last_exc or LLMError("LLM call failed")


def _call_groq(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    system_prompt: str,
    timeout_s: float,
    max_retries: int,
) -> LLMResult:
    t0 = time.monotonic()
    oai_messages = [{"role": "system", "content": system_prompt}, *messages]
    oai_tools = [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["parameters"],
            },
        }
        for t in tools
    ]
    data = _post_with_retry(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {settings.groq_api_key}", "Content-Type": "application/json"},
        payload={
            "model": settings.groq_model,
            "messages": oai_messages,
            "tools": oai_tools,
            "tool_choice": "auto",
            "temperature": 0.1,
        },
        timeout_s=timeout_s,
        max_retries=max_retries,
    )
    msg = data["choices"][0]["message"]
    calls: list[ToolCallSpec] = []
    for tc in msg.get("tool_calls") or []:
        raw_args = tc["function"].get("arguments") or "{}"
        args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        calls.append(ToolCallSpec(id=tc["id"], name=tc["function"]["name"], arguments=args))
    usage = data.get("usage") or {}
    return LLMResult(
        text=msg.get("content") or "",
        tool_calls=calls,
        tokens_in=int(usage.get("prompt_tokens") or 0),
        tokens_out=int(usage.get("completion_tokens") or 0),
        latency_ms=int((time.monotonic() - t0) * 1000),
    )


def _call_gemini(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    system_prompt: str,
    timeout_s: float,
    max_retries: int,
) -> LLMResult:
    t0 = time.monotonic()
    contents: list[dict[str, Any]] = []
    for m in messages:
        role = m["role"]
        if role == "user":
            contents.append({"role": "user", "parts": [{"text": m["content"]}]})
        elif role == "assistant":
            parts: list[dict[str, Any]] = []
            if m.get("content"):
                parts.append({"text": m["content"]})
            for tc in m.get("tool_calls") or []:
                fn = tc["function"]
                args = json.loads(fn["arguments"]) if isinstance(fn["arguments"], str) else fn["arguments"]
                parts.append({"functionCall": {"name": fn["name"], "args": args}})
            if parts:
                contents.append({"role": "model", "parts": parts})
        elif role == "tool":
            parsed = json.loads(m["content"]) if isinstance(m["content"], str) else m["content"]
            contents.append(
                {
                    "role": "user",
                    "parts": [{"functionResponse": {"name": m["name"], "response": parsed}}],
                }
            )

    func_decls = [
        {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}
        for t in tools
    ]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
    data = _post_with_retry(
        url,
        headers={"x-goog-api-key": settings.gemini_api_key, "Content-Type": "application/json"},
        payload={
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "tools": [{"functionDeclarations": func_decls}],
            "generationConfig": {"temperature": 0.1},
        },
        timeout_s=timeout_s,
        max_retries=max_retries,
    )
    cand = (data.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or []
    texts: list[str] = []
    calls: list[ToolCallSpec] = []
    for idx, p in enumerate(parts):
        if "text" in p:
            texts.append(p["text"])
        if "functionCall" in p:
            fc = p["functionCall"]
            calls.append(
                ToolCallSpec(
                    id=f"gem-{idx}-{fc['name']}",
                    name=fc["name"],
                    arguments=dict(fc.get("args") or {}),
                )
            )
    usage = data.get("usageMetadata") or {}
    return LLMResult(
        text="".join(texts).strip(),
        tool_calls=calls,
        tokens_in=int(usage.get("promptTokenCount") or 0),
        tokens_out=int(usage.get("candidatesTokenCount") or 0),
        latency_ms=int((time.monotonic() - t0) * 1000),
    )
