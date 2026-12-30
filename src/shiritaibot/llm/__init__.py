from __future__ import annotations

import asyncio
import hashlib
import json
import math
import socket
import ssl
import time
from collections import defaultdict, deque
from collections.abc import Callable
from copy import deepcopy
from typing import Any

import httpx

from shiritaibot.agent.goals import GOAL_USAGE
from shiritaibot.api.proactive import REPORT_TOOL
from shiritaibot.core import (
    PublicError,
    Reply,
    canonical,
    model_usage_session,
    model_usage_user,
    record_usage_for,
    turn_context_usage,
    uid,
)
from shiritaibot.core.errors import describe_error, exception_causes
from shiritaibot.core.logs import get_logger
from shiritaibot.i18n import Text, t
from shiritaibot.llm.media import ImageResolver
from shiritaibot.llm.scheduling import RequestSlots
from shiritaibot.llm.streaming import ResponseStreamError, TextDelta, collect_stream
from shiritaibot.llm.subscription import (
    LIMIT_EXCEEDED,
    PROTOCOL,
    RESOURCE,
    UNSUPPORTED_FIELDS,
    SubscriptionAccounts,
    SubscriptionError,
)
from shiritaibot.pricing import BUILTIN, PriceBook, lookup
from shiritaibot.store.statistics import cache_reported, tokens
from shiritaibot.tokens import (
    IMAGE_TOKENS as IMAGE_TOKENS,
)
from shiritaibot.tokens import (
    TokenCalibrator,
    count_payload_tokens,
    input_breakdown,
)

log = get_logger("llm.log.source")


def plain(message: dict) -> dict:
    return {k: v for k, v in message.items() if not k.startswith("_")}


def merge_body(base: dict, extra: dict) -> dict:
    """Merge nested protocol parameters without changing defaults or configuration."""
    result = deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_body(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def model_request_parameters(provider, model) -> dict:
    effort = model.reasoning_effort
    if not effort:
        return model.extra_body

    protocol = provider.protocol
    if protocol == "chat_completions":
        host = httpx.URL(provider.base_url).host
        if host == "openrouter.ai" or host.endswith(".openrouter.ai"):
            parameters = {"reasoning": {"effort": effort}}
        else:
            parameters = {"reasoning_effort": effort}
    elif protocol in {"responses", PROTOCOL}:
        parameters = {"reasoning": {"effort": effort}}
    elif protocol == "anthropic":
        parameters = {"output_config": {"effort": effort}}
    elif protocol == "gemini":
        parameters = {"generationConfig": {"thinkingConfig": {"thinkingLevel": effort}}}
    else:
        return model.extra_body

    extra = merge_body(model.extra_body, parameters)
    if protocol == "gemini":
        # Gemini rejects requests that supply both a thinking level and a token budget.
        extra["generationConfig"]["thinkingConfig"].pop("thinkingBudget", None)
    return extra


def listed_pricing(pricing) -> dict | None:
    """Per-million USD prices from an OpenRouter-style `pricing` object (USD per token).

    Return None for unpriced entries so an official endpoint can use its published tariff.
    """
    if not isinstance(pricing, dict):
        return None

    def per_million(key):
        try:
            value = float(pricing.get(key) or 0)
        except (TypeError, ValueError):
            return None
        # OpenRouter marks variable-price routers with -1.
        return round(value * 1_000_000, 6) if math.isfinite(value) and value >= 0 else None

    prices = {
        "price_input": per_million("prompt"),
        "price_cached": per_million("input_cache_read"),
        "price_output": per_million("completion"),
    }
    if None in prices.values() or not any(prices.values()):
        return None
    return {"currency": "USD", **prices}


def estimated_tokens(body: Any) -> int:
    return count_payload_tokens(body)


def content_parts(protocol: str, content: str | list[dict]) -> list[dict]:
    """Protocol blocks for message content; lists use Chat Completions text/image_url parts."""
    if isinstance(content, str):
        content = [{"type": "text", "text": content}] if content else []
    result = []
    for part in content:
        if part["type"] == "text":
            if protocol == "responses":
                result.append({"type": "input_text", "text": part["text"]})
            elif protocol == "gemini":
                result.append({"text": part["text"]})
            else:
                result.append(part)
            continue
        url = part["image_url"]["url"]
        if protocol == "responses":
            result.append({"type": "input_image", "image_url": url})
            continue
        if protocol == "chat_completions":
            result.append(part)
            continue
        mime, data = url.removeprefix("data:").split(";base64,", 1)
        if protocol == "anthropic":
            result.append(
                {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}}
            )
        else:
            result.append({"inlineData": {"mimeType": mime, "data": data}})
    return result


# Anthropic accepts at most four cache breakpoints per request.
ANTHROPIC_BREAKPOINTS = 4
# Blocks that accept `cache_control`; thinking blocks and empty text do not.
_CACHEABLE = {"text", "image", "document", "tool_use", "tool_result"}


def cache_marker(ttl: str = "") -> dict:
    return {"type": "ephemeral", **({"ttl": ttl} if ttl in {"5m", "1h"} else {})}


def mark_anthropic_cache(body: dict, ttl: str = "") -> dict:
    """Place prompt-cache breakpoints on tools, system and the conversation tail.

    The prefix order is tools → system → messages. A rolling breakpoint on the last
    user message (tool results included) lets step k+1 of a tool loop read what step k
    wrote; a second one on the previous user boundary keeps a hit when a single step
    appends more blocks than the provider's lookback window.
    """
    marker = cache_marker(ttl)
    used = 0
    if body.get("tools"):
        body["tools"][-1] = {**body["tools"][-1], "cache_control": marker}
        used += 1
    system = body.get("system")
    if isinstance(system, list) and system and system[-1].get("text"):
        system[-1] = {**system[-1], "cache_control": marker}
        used += 1
    # Only the two most recent user boundaries are worth a breakpoint.
    remaining = min(2, ANTHROPIC_BREAKPOINTS - used)
    for message in reversed(body.get("messages", [])):
        if remaining <= 0:
            break
        if message["role"] != "user":
            continue
        blocks = message["content"]
        for index in range(len(blocks) - 1, -1, -1):
            block = blocks[index]
            if block.get("type") in _CACHEABLE and (block["type"] != "text" or block.get("text")):
                blocks[index] = {**block, "cache_control": marker}
                remaining -= 1
                break
    return body


# Hosts known to accept `prompt_cache_key`; unknown compatible gateways may reject it.
PROMPT_CACHE_KEY_HOSTS = {"api.openai.com"}


def prompt_cache_key(scope: str, route: str) -> str:
    """A stable, opaque routing key so requests sharing a prefix land on the same cache.

    The session is hashed: the provider only needs equality, not the identifier itself.
    """
    return "srtb:" + hashlib.sha256(f"{scope}\0{route}".encode()).hexdigest()[:16]


def accepts_prompt_cache_key(provider) -> bool:
    if provider.protocol == PROTOCOL:
        return True
    if provider.protocol not in {"chat_completions", "responses"}:
        return False
    try:
        return httpx.URL(provider.base_url).host in PROMPT_CACHE_KEY_HOSTS
    except (httpx.InvalidURL, TypeError):
        return False


def chat_tool_calls(calls: list[dict], gemini: bool) -> list[dict]:
    """Gemini rejects replayed tool calls without a thought signature; others may reject the field."""
    if not gemini:
        return [{k: v for k, v in call.items() if k != "extra_content"} for call in calls]
    if any(((call.get("extra_content") or {}).get("google") or {}).get("thought_signature") for call in calls):
        return calls
    # Cross-model and legacy history has no signature; Gemini documents this bypass value.
    return [
        merge_body(
            call,
            {"extra_content": {"google": {"thought_signature": "skip_thought_signature_validator"}}},
        )
        for call in calls
    ]


def request_payload(
    protocol: str,
    model: str,
    system: str,
    messages: list[dict],
    tools: list[dict],
    max_output: int,
    *,
    opaque_key: str | None = None,
    cache_ttl: str = "",
) -> tuple[str, dict]:
    key = opaque_key or f"{protocol}:{model}"
    if protocol == "chat_completions":
        gemini = "gemini" in model.lower()
        history = []
        for message in messages:
            data = plain(message)
            opaque = message.get("_opaque", {})
            if opaque.get("key") == key and "reasoning_content" in opaque.get("data", {}):
                data["reasoning_content"] = opaque["data"]["reasoning_content"]
            if data.get("tool_calls"):
                data["tool_calls"] = chat_tool_calls(data["tool_calls"], gemini)
            history.append(data)
        body = {
            "model": model,
            "messages": [{"role": "system", "content": system}, *history],
            "max_completion_tokens": max_output,
            "stream": False,
        }
        if tools:
            body["tools"] = tools
        return "/chat/completions", body
    if protocol == "responses":
        items = []
        for message in messages:
            opaque = message.get("_opaque", {})
            if opaque.get("key") == key:
                items.extend(opaque["data"])
                continue
            if message["role"] == "tool":
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": message["tool_call_id"],
                        "output": message["content"],
                    }
                )
            else:
                content = message.get("content")
                if isinstance(content, list):
                    content = content_parts(protocol, content)
                if content:
                    items.append({"role": message["role"], "content": content})
                for call in message.get("tool_calls", []):
                    items.append(
                        {"type": "function_call", "call_id": call["id"], **call["function"]}
                    )
        return "/responses", {
            "model": model,
            "instructions": system,
            "input": items,
            "tools": [{"type": "function", **t["function"], "strict": False} for t in tools],
            "store": False,
            "include": ["reasoning.encrypted_content"],
            "max_output_tokens": max_output,
        }
    if protocol == "anthropic":
        history = []
        for message in messages:
            opaque = message.get("_opaque", {})
            role = "user" if message["role"] == "tool" else message["role"]
            if opaque.get("key") == key:
                blocks = opaque["data"]
            elif message["role"] == "tool":
                blocks = [
                    {
                        "type": "tool_result",
                        "tool_use_id": message["tool_call_id"],
                        "content": message["content"],
                    }
                ]
            else:
                blocks = content_parts(protocol, message.get("content") or "")
                blocks += [
                    {
                        "type": "tool_use",
                        "id": c["id"],
                        "name": c["function"]["name"],
                        "input": json.loads(c["function"]["arguments"]),
                    }
                    for c in message.get("tool_calls", [])
                ]
            if not blocks:
                continue
            if history and history[-1]["role"] == role:
                history[-1]["content"].extend(blocks)
            else:
                history.append({"role": role, "content": list(blocks)})
        return "/messages", mark_anthropic_cache(
            {
                "model": model,
                **({"system": [{"type": "text", "text": system}]} if system else {}),
                "messages": history,
                "max_tokens": max_output,
                "tools": [
                    {
                        "name": t["function"]["name"],
                        "description": t["function"]["description"],
                        "input_schema": t["function"]["parameters"],
                    }
                    for t in tools
                ],
            },
            cache_ttl,
        )
    if protocol == "gemini":
        history, names = [], {}
        for message in messages:
            for call in message.get("tool_calls", []):
                names[call["id"]] = call["function"]["name"]
            opaque = message.get("_opaque", {})
            if opaque.get("key") == key:
                parts = opaque["data"]
            elif message["role"] == "tool":
                parts = [
                    {
                        "functionResponse": {
                            "name": names.get(message["tool_call_id"], "unknown"),
                            "response": {"result": message["content"]},
                        }
                    }
                ]
            else:
                parts = content_parts(protocol, message.get("content") or "")
                parts += [
                    {
                        "functionCall": {
                            "name": c["function"]["name"],
                            "args": json.loads(c["function"]["arguments"]),
                        },
                        # Cross-model and legacy history has no Gemini signature.
                        # Google's documented sentinel permits replaying those calls;
                        # same-model opaque parts above keep their original signatures.
                        "thoughtSignature": "skip_thought_signature_validator",
                    }
                    for c in message.get("tool_calls", [])
                ]
            role = "model" if message["role"] == "assistant" else "user"
            if not parts:
                continue
            if history and history[-1]["role"] == role:
                history[-1]["parts"].extend(parts)
            else:
                history.append({"role": role, "parts": list(parts)})

        def clean(value: Any) -> Any:
            if isinstance(value, dict):
                return {
                    k: clean(v)
                    for k, v in value.items()
                    if k not in {"additionalProperties", "$schema"}
                }
            if isinstance(value, list):
                return [clean(v) for v in value]
            return value

        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": history,
            "generationConfig": {"maxOutputTokens": max_output},
        }
        if tools:
            declarations = [clean(tool["function"]) for tool in tools]
            for declaration in declarations:
                if declaration["name"] == "tool_call":
                    # The Schema dialect above strips additionalProperties. A JSON
                    # string can carry arbitrary discovered keys through Gemini.
                    declaration["parameters"]["properties"]["arguments"] = {
                        "type": "string", "description": t("tools.deferred.jsonArguments"),
                    }
                elif declaration["name"] == REPORT_TOOL:
                    # Gemini's parameters dialect has no if/then. LoopResult enforces the rule.
                    declaration["parameters"].pop("if", None)
                    declaration["parameters"].pop("then", None)
            body["tools"] = [{"functionDeclarations": declarations}]
        return f"/models/{model}:generateContent", body
    raise PublicError("llm.protocolUnsupported")


def parse_reply(protocol: str, model: str, data: dict, *, opaque_key: str | None = None) -> Reply:
    if data.get("error") or data.get("status") in ("failed", "cancelled"):
        raise ResponseStreamError(data.get("error"))
    key = opaque_key or f"{protocol}:{model}"
    calls, text = [], ""
    if protocol == "chat_completions":
        msg = data["choices"][0]["message"]
        return Reply(
            msg.get("content") or "",
            msg.get("tool_calls") or [],
            data.get("usage", {}),
            {"key": key, "data": msg},
        )
    if protocol == "responses":
        raw = data.get("output", [])
        for item in raw:
            if item["type"] == "message":
                text += "".join(
                    x.get("text", x.get("refusal", "")) for x in item.get("content", [])
                )
            elif item["type"] == "function_call":
                calls.append(
                    {
                        "id": item["call_id"],
                        "type": "function",
                        "function": {"name": item["name"], "arguments": item["arguments"]},
                    }
                )
        return Reply(text, calls, data.get("usage", {}), {"key": key, "data": raw})
    if protocol == "anthropic":
        raw = data.get("content", [])
        for block in raw:
            if block["type"] == "text":
                text += block["text"]
            elif block["type"] == "tool_use":
                calls.append(
                    {
                        "id": block["id"],
                        "type": "function",
                        "function": {"name": block["name"], "arguments": canonical(block["input"])},
                    }
                )
        return Reply(text, calls, data.get("usage", {}), {"key": key, "data": raw})
    raw = data["candidates"][0]["content"]["parts"]
    for part in raw:
        if "text" in part and not part.get("thought"):
            text += part["text"]
        if "functionCall" in part:
            call = part["functionCall"]
            calls.append(
                {
                    "id": call.get("id", uid()),
                    "type": "function",
                    "function": {
                        "name": call["name"],
                        "arguments": canonical(call.get("args", {})),
                    },
                }
            )
    return Reply(text, calls, data.get("usageMetadata", {}), {"key": key, "data": raw})


def failure(provider_id: str, exc: Exception) -> str:
    """Log/activity detail for a failed call: status, endpoint and the provider's own message."""
    return f"{provider_id}: {describe_error(exc, limit=400)}"


def context_rejected(exc: Exception) -> bool:
    if isinstance(exc, ResponseStreamError):
        error = exc.error
    elif isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {400, 413, 422}:
        try:
            data = exc.response.json()
        except ValueError:
            data = exc.response.text
        error = data.get("error") if isinstance(data, dict) else data
    else:
        return False
    if isinstance(error, dict):
        if error.get("code") in ("context_length_exceeded", "model_context_window_exceeded", "prompt_too_long", "input_too_long"):
            return True
        error = error.get("message")
    message = error.lower() if isinstance(error, str) else ""
    return any(phrase in message for phrase in (
        "maximum context length", "prompt is too long", "prompt too long", "input is too long",
        "exceeds the context window",
    )) or ("input token count" in message and "exceeds the maximum" in message)


def retryable_disconnect(exc: httpx.TransportError) -> bool:
    if isinstance(exc, httpx.RemoteProtocolError):
        # httpcore also raises RemoteProtocolError for malformed HTTP/1.1 responses.
        if str(exc) != "Server disconnected without sending a response.":
            return False
    elif not isinstance(exc, (httpx.ConnectError, httpx.ReadError, httpx.WriteError)):
        return False
    # HTTPX wraps both a dropped TLS handshake and certificate errors in ConnectError.
    for cause in exception_causes(exc):
        if isinstance(cause, ssl.SSLError) and not isinstance(cause, ssl.SSLEOFError):
            return False
        if isinstance(cause, socket.gaierror) and cause.errno != socket.EAI_AGAIN:
            return False
    return True


def response_error_code(response: httpx.Response) -> str | None:
    try:
        return response.json()["error"]["code"]
    except (KeyError, TypeError, ValueError):
        return None


def subscription_body(body: dict, model: str) -> dict:
    for field in UNSUPPORTED_FIELDS:
        body.pop(field, None)
    body["model"] = model
    if body.get("tools"):
        functions = []
        supported = []
        for tool in body["tools"]:
            if tool.get("type") in {"function", "custom"}:
                functions.append(tool)
            elif tool.get("type") in {"namespace", "web_search", "web_search_preview"}:
                supported.append(tool)
        if functions:
            supported.append(
                {
                    "type": "namespace",
                    "name": "shiritaibot",
                    "description": "Tools available in ShiritaiBot.",
                    "tools": functions,
                }
            )
            choice = body.get("tool_choice")
            if isinstance(choice, dict) and choice.get("type") in {"function", "custom"}:
                body["tool_choice"] = {**choice, "namespace": "shiritaibot"}
        body["tools"] = supported
    return body


def input_limit(cfg, model, route, reserved_output):
    if model.max_context:
        return model.max_context - reserved_output
    # With no declared physical window, the conversation policy caps input.
    # Auxiliary calls (e.g. summarizing that history) have their own model route.
    if route in {"agent", "agent_chat", "chat"}:
        return cfg.policy.max_context_tokens
    return None


def model_payload(provider, model, system, messages, tools, *, tool_free=False):
    """Build the provider input and its effective output reservation together."""
    subscription = provider.protocol == PROTOCOL
    protocol = "responses" if subscription else provider.protocol
    opaque_key = f"{PROTOCOL}:{provider.id}:{model.model}" if subscription else None
    path, body = request_payload(
        protocol, model.model, system, messages, tools, model.max_output,
        opaque_key=opaque_key, cache_ttl=model.cache_ttl,
    )
    body = merge_body(body, model_request_parameters(provider, model))
    if tool_free:
        for field in ("tools", "tool_choice", "parallel_tool_calls", "toolConfig", "tool_config"):
            body.pop(field, None)
    if protocol == "chat_completions" and "max_tokens" in model.extra_body:
        body.pop("max_completion_tokens", None)
    if subscription:
        body = subscription_body(body, model.model)
    generation = body.get("generationConfig")
    output_limit = {
        "chat_completions": body.get("max_tokens", body.get("max_completion_tokens")),
        "responses": body.get("max_output_tokens"),
        "anthropic": body.get("max_tokens"),
        "gemini": generation.get("maxOutputTokens") if isinstance(generation, dict) else None,
    }[protocol]
    reserved = output_limit if isinstance(output_limit, int) and output_limit > 0 else model.max_output
    return protocol, opaque_key, path, body, reserved


class ProviderManager:
    def __init__(self, config, vault, store):
        self.config, self.vault, self.store = config, vault, store
        self.client = httpx.AsyncClient(follow_redirects=False, timeout=120)
        self.image_prefetches: dict[str, asyncio.Task] = {}
        self._image_slots = asyncio.Semaphore(3)
        self._closing = False
        self.slots = RequestSlots(config)
        self.subscriptions = SubscriptionAccounts(vault, store)
        self.calibrator = TokenCalibrator()
        self._calibration_loaded = False
        # Recent call failures per provider, so the WebUI can warn before extraction
        # quietly backs off for half an hour with no visible sign.
        self.failures: dict[str, deque[float]] = defaultdict(deque)

    async def _ensure_calibration(self) -> None:
        if self._calibration_loaded:
            return
        self._calibration_loaded = True
        if self.store is not None:
            saved = await self.store.get("token_calibration", "models")
            self.calibrator.load(saved)

    async def _observe_calibration(self, model_key: str, raw_estimate: int, actual_tokens: int) -> None:
        if self.calibrator.observe(model_key, raw_estimate, actual_tokens) is not None and self.store is not None:
            await self.store.put("token_calibration", "models", self.calibrator.export())

    def record_failure(self, provider_id: str) -> None:
        now_ = time.monotonic()
        stamps = self.failures[provider_id]
        stamps.append(now_)
        while stamps and now_ - stamps[0] > 900:
            stamps.popleft()

    def failing(self, threshold: int = 3) -> dict[str, int]:
        now_ = time.monotonic()
        result = {}
        for provider_id, stamps in self.failures.items():
            while stamps and now_ - stamps[0] > 900:
                stamps.popleft()
            if len(stamps) >= threshold:
                result[provider_id] = len(stamps)
        return result

    def prefetch_image(self, scope: str, ref: str, mode: str = "chat") -> None:
        """Warm passive group images without blocking the OneBot event consumer."""
        if self._closing or ref in self.image_prefetches or len(self.image_prefetches) >= 16:
            return  # A burst can still use the normal on-demand path.
        settings = self.config.value
        cfg = settings.with_session_routes(scope)
        enabled = set(cfg.text_generation_models())
        image_models = {m.id for m in cfg.models if m.id in enabled and "image" in m.modalities}
        caption = cfg.vision.caption and not image_models.isdisjoint(cfg.routes.get("vision", ()))
        if not image_models or not (cfg.vision.max_images or caption):
            return

        async def fetch():
            try:
                # AgentRuntime.route can split Agent turns. Interjections always use Chat.
                routes = {"agent"} if mode == "agent" else {"chat"}
                if mode == "agent" and cfg.agent_split and cfg.routes.get("router"):
                    routes.add("agent_chat")
                group = cfg.group_context
                if group.interject_mode == "heartflow" or (
                    group.interject_mode == "simple" and group.interject_probability > 0
                ):
                    routes.add("chat")
                candidates = {m for route in routes for m in cfg.routes.get(route, ())}
                # /model only applies to eligible speakers. A later turn may use either.
                usable = enabled if caption else image_models
                if candidates.isdisjoint(usable):
                    selected = await self.store.get("session_model", scope)
                    if not selected or selected.get("model") not in usable:
                        return
                async with asyncio.timeout(30), self._image_slots:
                    # Reloads can revoke group access while a download is still queued.
                    if self.config.value is not settings:
                        return
                    await ImageResolver(self, scope, cfg).load_bytes(ref, prefetch=True)
            except Exception as exc:
                log.debug("llm.media.log.cacheFailed", exc=exc)

        task = asyncio.create_task(fetch())
        self.image_prefetches[ref] = task
        task.add_done_callback(lambda _: self.image_prefetches.pop(ref, None))

    async def close(self) -> None:
        self._closing = True
        for task in self.image_prefetches.values():
            task.cancel()
        await asyncio.gather(*self.image_prefetches.values(), return_exceptions=True)
        await self.client.aclose()

    async def _request(
        self, provider, method: str, url: str, *, stream_protocol=None, on_text=None, on_phase=None, **kwargs
    ) -> httpx.Response:
        async def send(client):
            for attempt in range(provider.max_retries + 1):
                delay = min(20, 2**attempt)
                response = None
                try:
                    started = time.monotonic()
                    async with self.slots.slot(model_usage_user.get()):
                        # Record the successful attempt's start, even if the stream spans a price change.
                        requested_at = time.time()
                        async with client.stream(
                            method, url, timeout=provider.timeout, **kwargs
                        ) as response:
                            content_type = response.headers.get("content-type", "").strip().lower()
                            # Subscription requests always use SSE, including when the header is absent.
                            if (
                                stream_protocol
                                and response.is_success
                                and (
                                    "text/event-stream" in content_type
                                    or (stream_protocol == PROTOCOL and not content_type)
                                )
                            ):
                                data, timing = await collect_stream(stream_protocol, response, started, on_text, on_phase)
                                return httpx.Response(
                                    response.status_code,
                                    json=data,
                                    request=response.request,
                                    extensions={"streamed": True, "model_timing": {**timing, "requested_at": requested_at}},
                                )
                            if stream_protocol == PROTOCOL and response.is_success:
                                raise ResponseStreamError(None)
                            await response.aread()
                            response.extensions["model_timing"] = {"requested_at": requested_at}
                except httpx.TimeoutException:
                    if attempt == provider.max_retries:
                        raise
                    if on_text:
                        on_text("")
                except httpx.TransportError as exc:
                    # A response may already have emitted SSE deltas. Never replay it on disconnect.
                    if response is not None or attempt == provider.max_retries or not retryable_disconnect(exc):
                        raise
                    log.info(
                        Text(
                            "llm.log.retryDisconnect", error=type(exc).__name__, delay=delay,
                            retry=attempt + 1, retries=provider.max_retries,
                        ),
                        provider.id,
                    )
                else:
                    if (
                        response.status_code not in {429, 500, 502, 503, 504}
                        or attempt == provider.max_retries
                        or (
                            provider.protocol == PROTOCOL
                            and response_error_code(response) == LIMIT_EXCEEDED
                        )
                    ):
                        response.raise_for_status()
                        return response
                    try:
                        delay = min(20, max(0, float(response.headers.get("retry-after", delay))))
                    except ValueError:
                        pass
                await asyncio.sleep(delay)
            raise AssertionError("unreachable retry state")

        if provider.proxy:
            # Scoped clients avoid stale proxy settings after saving or testing a draft.
            async with httpx.AsyncClient(
                proxy=provider.proxy, follow_redirects=False, trust_env=False
            ) as client:
                return await send(client)
        return await send(self.client)

    async def _generate(self, provider, path, body, headers, stream, on_text=None, on_phase=None):
        if provider.protocol == PROTOCOL:
            return await self._request(
                provider,
                "POST",
                RESOURCE + path,
                json={**body, "store": False, "stream": True},
                headers={**headers, "Accept": "text/event-stream"},
                stream_protocol=PROTOCOL,
                on_text=on_text,
                on_phase=on_phase,
            )
        base = provider.base_url.rstrip("/")
        if provider.protocol == "gemini":
            body.pop("stream", None)  # Gemini selects the mode in the URL.
        if stream:
            protocol = provider.protocol
            if protocol == "gemini":
                stream_path = (
                    path.replace(":generateContent", ":streamGenerateContent") + "?alt=sse"
                )
                stream_body = body
            else:
                stream_path = path
                stream_body = {**body, "stream": True}
                if protocol == "chat_completions":
                    stream_body["stream_options"] = {
                        "include_usage": True,
                        **(body.get("stream_options") or {}),
                    }
            try:
                return await self._request(
                    provider,
                    "POST",
                    base + stream_path,
                    json=stream_body,
                    headers=headers,
                    stream_protocol=protocol,
                    on_text=on_text,
                    on_phase=on_phase,
                )
            except httpx.HTTPStatusError as exc:
                # Compatibility gateways may implement only the buffered endpoint.
                status = exc.response.status_code
                if not (
                    (status in {400, 422, 501} and "stream" in exc.response.text.lower())
                    or (protocol == "gemini" and status in {404, 405, 501})
                ):
                    raise
                if protocol != "gemini":
                    body = {**body, "stream": False}
                    body.pop("stream_options", None)
        return await self._request(provider, "POST", base + path, json=body, headers=headers)

    async def _record_call(self, model, protocol, status, usage=None, timing=None, *, route, scope=None):
        charge = GOAL_USAGE.get()
        if charge is not None and usage:
            await charge(tokens(usage, protocol)["total_tokens"])
        await self.store.put(
            "usage",
            uid(),
            {
                "model": model.id,
                "model_label": model.display_name,
                "provider": model.provider,
                "protocol": protocol,
                "route": route,
                "status": status,
                "usage": usage or {},
                "user_id": model_usage_user.get(),
                "total_tokens": tokens(usage or {}, protocol)["total_tokens"],
                **(timing or {}),
            },
            model_usage_session.get() if scope is None else scope,
        )

    async def discover(self, provider, book: PriceBook = BUILTIN) -> list[dict]:
        if provider.protocol == PROTOCOL:
            token = await self.subscriptions.access_token(provider)
            try:
                response = await self._request(
                    provider,
                    "GET",
                    RESOURCE + "/models",
                    headers={"Authorization": f"Bearer {token}"},
                )
                rows = response.json()["models"]
                if not isinstance(rows, list):
                    raise TypeError
                return [
                    {
                        "id": row["slug"],
                        "name": row.get("display_name") or row["slug"],
                        "max_output": 16384,
                    }
                    for row in rows
                    if isinstance(row, dict)
                    and row.get("visibility") == "list"
                    and isinstance(row.get("slug"), str)
                    and row["slug"]
                ]
            except (httpx.HTTPError, KeyError, TypeError, ValueError):
                raise PublicError("llm.subscriptionModels") from None
        ref = provider.api_key
        token = await self.vault.resolve(ref) if ref.startswith(("env:", "secret:")) else ref
        headers = {}
        if provider.protocol == "anthropic":
            headers = {"x-api-key": token, "anthropic-version": "2023-06-01"}
        elif provider.protocol == "gemini":
            headers = {"x-goog-api-key": token}
        elif token:
            headers = {"Authorization": f"Bearer {token}"}
        if provider.protocol == "systemone":
            # TypeSafe publishes model routes instead of a listing endpoint, and OpenRouter's
            # /models omits decision models, so offer each host's own names.
            host = httpx.URL(provider.base_url).host
            keys = (
                ("~typesafe/jev-latest",)
                if host == "openrouter.ai" or host.endswith(".openrouter.ai")
                else ("jev-latest", "jev-preview")
            )
            return [{"id": key, "name": key, "max_output": 16384} for key in keys]
        base = provider.base_url.rstrip("/")
        params, found, cursors = {}, {}, set()
        try:
            for _ in range(100):
                response = await self._request(
                    provider, "GET", base + "/models", headers=headers, params=params
                )
                body = response.json()
                if not isinstance(body, dict):
                    raise PublicError("llm.modelsInvalid")
                rows = body.get("models" if provider.protocol == "gemini" else "data")
                if not isinstance(rows, list):
                    raise PublicError("llm.modelsInvalidHint")
                for row in rows:
                    if not isinstance(row, dict):
                        raise PublicError("llm.modelEntryInvalid")
                    if provider.protocol == "gemini":
                        methods = row.get("supportedGenerationMethods", [])
                        if methods and "generateContent" not in methods:
                            continue
                        key = row["name"].removeprefix("models/")
                    else:
                        key = row["id"]
                    if not isinstance(key, str) or not key:
                        raise PublicError("llm.modelNameInvalid")
                    tariff = lookup(provider, key, book)
                    found[key] = {
                        "id": key,
                        "name": row.get("displayName", row.get("display_name", key)),
                        "max_output": row.get("outputTokenLimit", 16384),
                        "pricing": tariff.fields() if tariff else listed_pricing(row.get("pricing")),
                    }
                cursor = (
                    body.get("nextPageToken")
                    if provider.protocol == "gemini"
                    else (body.get("last_id") if body.get("has_more") else None)
                )
                if not cursor:
                    return sorted(found.values(), key=lambda row: row["id"])
                if cursor in cursors:
                    raise PublicError("llm.cursorRepeated")
                cursors.add(cursor)
                params = {"pageToken" if provider.protocol == "gemini" else "after_id": cursor}
            raise PublicError("llm.tooManyPages")
        except httpx.HTTPStatusError as exc:
            raise PublicError(
                "llm.modelsHttp", status_code=exc.response.status_code
            ) from None
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            raise PublicError("llm.modelsUnreadable") from None

    async def history_budget(self, cfg, route: str, system: str, tools: list[dict], *, tool_free=False) -> int | None:
        """Raw history tokens that fit on at least one usable route candidate."""
        await self._ensure_calibration()
        limits = []
        for model_id in cfg.routes.get(route, []):
            model = next((m for m in cfg.models if m.id == model_id and m.enabled), None)
            if not model or model.kind == "embedding":
                continue
            provider = next((p for p in cfg.providers if p.id == model.provider and p.enabled), None)
            if not provider or provider.protocol == "systemone":
                continue
            _, _, _, body, reserved = model_payload(provider, model, system, [], tools, tool_free=tool_free)
            available = input_limit(cfg, model, route, reserved)
            if available is None:
                return None
            ratio = self.calibrator.ratio(f"{provider.id}/{model.model}")
            limits.append(max(0, math.floor(available / ratio) - count_payload_tokens(body)))
        return max(limits, default=None)

    async def complete(
        self,
        route: str,
        system: str,
        messages: list[dict],
        tools: list[dict],
        settings=None,
        scope: str | None = None,
        *,
        tool_free: bool = False,
        track_context: bool = False,
        quiet: bool = False,
        skill_prompt: str = "",
        on_text: TextDelta | None = None,
        on_phase: Callable[[str], None] | None = None,
    ) -> Reply:
        """Use scope for attribution and image resolution. An empty delta discards a preview."""
        # Media captioning can make nested calls on a separate route.
        context_session, turn_skills = turn_context_usage.get() if route in {"chat", "agent", "agent_chat"} else ("", "")
        if track_context:
            context_session = context_session or scope
        cfg = settings or self.config.value
        candidates = cfg.routes.get(route, [])
        if not candidates:
            raise PublicError("llm.routeMissing", route=route)
        images = ImageResolver(self, scope, cfg) if scope else None
        if images and not images.present(messages):
            images = None
        context_skipped = decision_only = False
        subscription_error = ""
        failures: list[str] = []
        for model_id in candidates:
            model = next((m for m in cfg.models if m.id == model_id and m.enabled), None)
            provider = next(
                (p for p in cfg.providers if model and p.id == model.provider and p.enabled),
                None,
            )
            if not model or not provider or model.kind == "embedding":
                continue
            if provider.protocol == "systemone":
                decision_only = True
                continue
            # Captioning calls complete() itself, so it must run outside the semaphore.
            sent = messages
            if images:
                with record_usage_for(images.scope):
                    sent = await images.render(messages, model)
            subscription = provider.protocol == PROTOCOL
            protocol, opaque_key, path, body, reserved_output = model_payload(
                provider, model, system, sent, tools, tool_free=tool_free,
            )
            if accepts_prompt_cache_key(provider):
                body.setdefault("prompt_cache_key", prompt_cache_key(scope or model_usage_session.get(), route))
            await self._ensure_calibration()
            model_key = f"{provider.id}/{model.model}"
            raw_estimate = count_payload_tokens(body)
            estimate = self.calibrator.calibrate(model_key, raw_estimate)
            available = input_limit(cfg, model, route, reserved_output)
            if available is not None and estimate > available:
                context_skipped = True
                if quiet:
                    continue
                log.warning(
                    Text("llm.log.contextTooLong", display_name=model.display_name, max_context=model.max_context or available), route
                )
                await self.store.activity("provider.context_limit", model.display_name)
                continue
            started = time.monotonic()
            try:
                if subscription:
                    token = await self.subscriptions.access_token(provider, inference=True)
                else:
                    ref = provider.api_key
                    token = (
                        await self.vault.resolve(ref)
                        if ref.startswith(("env:", "secret:"))
                        else ref
                    )
                headers = {"Content-Type": "application/json"}
                if protocol == "anthropic":
                    headers.update({"x-api-key": token, "anthropic-version": "2023-06-01"})
                elif protocol == "gemini":
                    headers["x-goog-api-key"] = token
                elif token:
                    headers["Authorization"] = f"Bearer {token}"
                stream = model.extra_body.get("stream") is not False

                async def generate(payload) -> httpx.Response:
                    return await self._generate(
                        provider,
                        path,
                        payload,
                        headers,
                        stream,
                        **({"on_text": on_text} if on_text else {}),
                        **({"on_phase": on_phase} if on_phase else {}),
                    )

                try:
                    response = await generate(body)
                except httpx.HTTPStatusError as exc:
                    # Endpoints that do not know the cache key reject it as unknown.
                    if not (
                        "prompt_cache_key" in body
                        and exc.response.status_code in {400, 422}
                        and "prompt_cache_key" in exc.response.text
                    ):
                        raise
                    body.pop("prompt_cache_key")
                    response = await generate(body)
                reply = parse_reply(protocol, model.model, response.json(), opaque_key=opaque_key)
                reply.streamed = response.extensions.get("streamed", False)
                if subscription:
                    self.subscriptions.clear_limit(provider.id, started)
                await self._record_call(
                    model,
                    provider.protocol,
                    "ok",
                    reply.usage,
                    response.extensions.get("model_timing"),
                    route=route,
                    scope=scope,
                )
                counted = tokens(reply.usage or {}, protocol)
                used = counted["input_tokens"]
                if used and raw_estimate:
                    await self._observe_calibration(model_key, raw_estimate, used)
                if context_session:
                    mode = "work" if route == "agent" else "chat"
                    snapshot = {
                        "model": model.display_name or model.model,
                        "used": used or estimate,
                        "limit": model.max_context or None,
                        "limit_source": "window" if model.max_context else "budget",
                        "estimated": not used,
                        "breakdown": input_breakdown(body, used or estimate, skill_prompt or turn_skills),
                        "reserved_output": reserved_output if model.max_context else 0,
                    }
                    # Cache accounting for this very call; omitted when the provider is silent.
                    if used and cache_reported(reply.usage or {}):
                        snapshot["cache"] = {
                            "cached": counted["cached_tokens"],
                            "input": used,
                        }
                    await self.store.record_context_usage(context_session, mode, snapshot)
                log.debug(
                    t("llm.replied", display_name=model.display_name, value=time.monotonic() - started)
                    + (t("llm.toolCalls", count=len(reply.calls)) if reply.calls else ""),
                    route,
                )
                return reply
            except SubscriptionError as exc:
                subscription_error = str(exc)
            except (
                httpx.HTTPError,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                AttributeError,
            ) as exc:
                if on_text:
                    on_text("")
                if context_rejected(exc):
                    context_skipped = True
                    await self._record_call(model, provider.protocol, "failed", route=route, scope=scope)
                    if not quiet:
                        await self.store.activity("provider.context_limit", model.display_name)
                    continue
                if subscription and (
                    (isinstance(exc, ResponseStreamError) and exc.code == LIMIT_EXCEEDED)
                    or (
                        isinstance(exc, httpx.HTTPStatusError)
                        and response_error_code(exc.response) == LIMIT_EXCEEDED
                    )
                ):
                    self.subscriptions.mark_limit(provider.id)
                    subscription_error = t("llm.subscriptionLimit")
                await self._record_call(model, provider.protocol, "failed", route=route, scope=scope)
                self.record_failure(provider.id)
                if quiet:
                    continue
                detail = failure(provider.id, exc)
                # This summary can reach group chats; provider, model and endpoint stay in the log.
                failures.append(describe_error(exc, limit=300, endpoint=False))
                log.warning(
                    Text("llm.log.candidateFailed", display_name=model.display_name, failure=detail),
                    route,
                )
                await self.store.activity("provider.failed", detail)
        if subscription_error:
            raise SubscriptionError(subscription_error)
        if context_skipped:
            raise PublicError(
                "llm.contextTooLong"
            )
        if decision_only:
            raise PublicError(
                "llm.decisionOnly", route=route
            )
        if failures:
            # Say why each candidate failed; the generic hint alone sends everyone back to the code.
            raise PublicError("llm.allFailedDetail", failures=t("logs.errorSeparator").join(failures))
        raise PublicError("llm.allFailed")

    def embedding_model(self, settings=None, route: str = "embedding"):
        """(model, provider) serving the route, or None; only the first usable one counts."""
        cfg = settings or self.config.value
        for model_id in cfg.routes.get(route, []):
            model = next(
                (m for m in cfg.models if m.id == model_id and m.enabled and m.kind == "embedding"),
                None,
            )
            provider = next(
                (p for p in cfg.providers if model and p.id == model.provider and p.enabled), None
            )
            if model and provider:
                if provider.protocol != PROTOCOL:
                    return model, provider
        return None

    @staticmethod
    def embedding_key(model) -> str:
        # Vectors from different models or dimensions never share an index.
        return f"{model.provider}:{model.model}" + (f"@{model.dims}" if model.dims else "")

    async def embed(
        self, texts: list[str], *, query: bool = False, settings=None, route: str = "embedding"
    ) -> tuple[str, list[list[float]]]:
        """Vectors from the embedding route's model, keyed by `embedding_key`."""
        selected = self.embedding_model(settings, route)
        if selected is None:
            raise PublicError("llm.noEmbedding")
        model, provider = selected
        ref = provider.api_key
        token = await self.vault.resolve(ref) if ref.startswith(("env:", "secret:")) else ref
        headers = {"Content-Type": "application/json"}
        base = provider.base_url.rstrip("/")
        if provider.protocol == "gemini":
            headers["x-goog-api-key"] = token
            task = "RETRIEVAL_QUERY" if query else "RETRIEVAL_DOCUMENT"
            url = f"{base}/models/{model.model}:batchEmbedContents"
            body: dict[str, Any] = {
                "requests": [
                    {
                        "model": f"models/{model.model}",
                        "content": {"parts": [{"text": text}]},
                        "taskType": task,
                        **({"outputDimensionality": model.dims} if model.dims else {}),
                    }
                    for text in texts
                ]
            }
        else:
            if token:
                headers["Authorization"] = f"Bearer {token}"
            url = base + "/embeddings"
            body = {"model": model.model, "input": texts, **model.extra_body}
            if model.dims:
                body["dimensions"] = model.dims
        try:
            response = await self._request(provider, "POST", url, json=body, headers=headers)
            data = response.json()
            if provider.protocol == "gemini":
                vectors = [row["values"] for row in data["embeddings"]]
            else:
                rows = sorted(data["data"], key=lambda row: row.get("index", 0))
                vectors = [row["embedding"] for row in rows]
            if len(vectors) != len(texts) or any(
                not v or len(v) != len(vectors[0]) for v in vectors
            ):
                raise ValueError("embedding count or dimensions mismatch")
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            await self._record_call(model, "embedding", "failed", route=route)
            log.warning(
                Text("llm.log.embeddingFailed", display_name=model.display_name, failure=failure(provider.id, exc)),
                route,
            )
            await self.store.activity("provider.failed", failure(provider.id, exc))
            self.record_failure(provider.id)
            raise PublicError("llm.embeddingFailed") from None
        await self._record_call(
            model, "embedding", "ok", data.get("usage") or data.get("usageMetadata"),
            response.extensions.get("model_timing"), route=route,
        )
        return self.embedding_key(model), vectors

    async def decide(
        self, route: str, state: str | dict, questions: dict, settings=None
    ) -> dict | None:
        """Ask the route's System One decision models; None lets callers fall back to text."""
        cfg = settings or self.config.value
        for model_id in cfg.routes.get(route, []):
            model = next((m for m in cfg.models if m.id == model_id and m.enabled), None)
            provider = next(
                (
                    p
                    for p in cfg.providers
                    if model and p.id == model.provider and p.enabled and p.protocol == "systemone"
                ),
                None,
            )
            if not model or not provider:
                continue
            ref = provider.api_key
            token = await self.vault.resolve(ref) if ref.startswith(("env:", "secret:")) else ref
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            try:
                response = await self._request(
                    provider,
                    "POST",
                    provider.base_url.rstrip("/") + "/systemone",
                    json={"model": model.model, "state": state, "questions": questions},
                    headers=headers,
                )
                data = response.json()
                answers = data["answers"]
                if not isinstance(answers, dict) or answers.keys() != questions.keys():
                    raise ValueError("incomplete answers")
                await self._record_call(model, "systemone", "ok", data.get("usage"), route=route)
                return answers
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                await self._record_call(model, "systemone", "failed", route=route)
                log.warning(
                    Text("llm.log.decisionFailed", display_name=model.display_name, failure=failure(provider.id, exc)), route
                )
                await self.store.activity("provider.failed", failure(provider.id, exc))
                self.record_failure(provider.id)
        return None
