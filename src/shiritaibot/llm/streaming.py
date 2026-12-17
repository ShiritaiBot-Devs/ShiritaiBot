"""Collect provider SSE replies and optionally publish visible text as it arrives."""

from __future__ import annotations

import json
import time
from collections.abc import Callable

import httpx

TextDelta = Callable[[str], None]


async def _events(response: httpx.Response):
    # All events delivered in one network chunk share its arrival time, so a
    # buffering gateway cannot turn JSON parsing time into apparent token speed.
    pending = ""
    lines = []
    saw_cr = False
    async for chunk in response.aiter_text():
        arrived = time.monotonic()
        if saw_cr:
            chunk = chunk.removeprefix("\n")
        saw_cr = chunk.endswith("\r")
        pieces = (pending + chunk.replace("\r\n", "\n").replace("\r", "\n")).split("\n")
        pending = pieces.pop()
        for line in pieces:
            if line.startswith("data:"):
                lines.append(line[5:].removeprefix(" "))
            elif not line and lines:
                yield "\n".join(lines), arrived
                lines.clear()


class ChatStream:
    def __init__(self):
        self.message: dict = {"role": "assistant"}
        self.calls = {}
        self.usage = {}
        self.finished = False

    def add(self, event, on_text, on_phase=None):
        if event.get("usage"):
            self.usage = event["usage"]
        output = False
        for choice in event.get("choices", []):
            if choice.get("index", 0) != 0:
                continue
            self.finished |= bool(choice.get("finish_reason"))
            delta = choice.get("delta") or {}
            if on_phase and delta.get("tool_calls") and not self.calls:
                on_phase("commentary")
            if on_text and delta.get("content"):
                on_text(delta["content"])
            for key in ("content", "reasoning_content", "refusal"):
                if delta.get(key):
                    self.message[key] = self.message.get(key, "") + delta[key]
                    output = True
            for part in delta.get("tool_calls") or []:
                index = part.get("index")
                if index is None:
                    # Gemini's OpenAI endpoint sends each call whole and omits the index.
                    index = next(
                        (i for i, c in self.calls.items() if part.get("id") and c["id"] == part["id"]),
                        max(self.calls, default=-1) + 1,
                    )
                call = self.calls.setdefault(
                    index,
                    {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                )
                if part.get("id"):
                    call["id"] = part["id"]
                # Provider extensions such as Gemini's extra_content.google.thought_signature
                # must be replayed with the call on the next request.
                for key, value in part.items():
                    if key not in {"index", "id", "type", "function"} and value is not None:
                        call[key] = value
                for key in ("name", "arguments"):
                    if value := (part.get("function") or {}).get(key):
                        call["function"][key] += value
                        output = True
        return output

    def result(self):
        if self.calls:
            self.message["tool_calls"] = [self.calls[i] for i in sorted(self.calls)]
        return {"choices": [{"message": self.message}], "usage": self.usage}


class ResponseStreamError(ValueError):
    def __init__(self, error):
        super().__init__("response failed")
        self.error = error
        self.code = error.get("code") if isinstance(error, dict) else None


class ResponsesStream:
    def __init__(self, require_completed=False):
        self.response = {}
        self.finished = False
        self.require_completed = require_completed

    def add(self, event, on_text, on_phase=None):
        kind = event["type"]
        if kind in {"response.failed", "response.cancelled"}:
            error = event.get("response", {}).get("error") or {}
            raise ResponseStreamError(error)
        if self.require_completed and kind == "response.incomplete":
            raise ResponseStreamError(None)
        if kind in {"response.completed", "response.incomplete"}:
            self.response = event["response"]
            self.finished = True
        if on_phase and kind == "response.output_item.added":
            item = event.get("item") or {}
            if item.get("type") == "function_call":
                on_phase("commentary")
            elif item.get("phase") in ("commentary", "final_answer"):
                on_phase(item["phase"])
        if on_text and kind in {"response.output_text.delta", "response.refusal.delta"}:
            if text := event.get("delta"):
                on_text(text)
        return kind in {
            "response.output_text.delta",
            "response.refusal.delta",
            "response.reasoning_text.delta",
            "response.reasoning_summary_text.delta",
            "response.function_call_arguments.delta",
        } and bool(event.get("delta"))

    def result(self):
        return self.response


class AnthropicStream:
    def __init__(self):
        self.blocks = {}
        self.arguments = {}
        self.usage = {}
        self.finished = False

    def add(self, event, on_text, on_phase=None):
        kind = event["type"]
        if kind == "message_start":
            self.usage.update(event["message"].get("usage", {}))
        elif kind == "content_block_start":
            block = event["content_block"]
            self.blocks[event["index"]] = block
            if on_phase and block["type"] == "tool_use":
                on_phase("commentary")
            if on_text and block["type"] == "text" and block.get("text"):
                on_text(block["text"])
            return bool(block.get("text") or block.get("thinking") or block.get("name"))
        elif kind == "content_block_delta":
            index, delta = event["index"], event["delta"]
            block = self.blocks[index]
            if "partial_json" in delta:
                self.arguments[index] = self.arguments.get(index, "") + delta["partial_json"]
                return bool(delta["partial_json"])
            if "citation" in delta:
                block.setdefault("citations", []).append(delta["citation"])
            for key in ("text", "thinking", "signature"):
                if key in delta:
                    block[key] = block.get(key, "") + delta[key]
                    if on_text and key == "text" and block["type"] == "text" and delta[key]:
                        on_text(delta[key])
                    return key != "signature" and bool(delta[key])
        elif kind == "message_delta":
            self.usage.update(event.get("usage") or {})
        elif kind == "message_stop":
            self.finished = True
        return False

    def result(self):
        for index, arguments in self.arguments.items():
            if arguments:
                self.blocks[index]["input"] = json.loads(arguments)
        return {"content": [self.blocks[i] for i in sorted(self.blocks)], "usage": self.usage}


class GeminiStream:
    def __init__(self):
        self.parts = []
        self.usage = {}
        self.finished = False

    def add(self, event, on_text, on_phase=None):
        self.usage.update(event.get("usageMetadata") or {})
        output = False
        for candidate in event.get("candidates", []):
            if candidate.get("index", 0) != 0:
                continue
            parts = candidate.get("content", {}).get("parts", [])
            self.parts.extend(parts)
            if on_phase and any(part.get("functionCall") for part in parts):
                on_phase("commentary")
            if on_text:
                for part in parts:
                    if part.get("text") and not part.get("thought"):
                        on_text(part["text"])
            self.finished |= bool(candidate.get("finishReason"))
            output |= any(part.get("text") or part.get("functionCall") for part in parts)
        return output

    def result(self):
        return {"candidates": [{"content": {"parts": self.parts}}], "usageMetadata": self.usage}


async def collect_stream(
    protocol, response, started, on_text: TextDelta | None = None, on_phase: Callable[[str], None] | None = None
):
    collector = {
        "chat_completions": ChatStream,
        "responses": ResponsesStream,
        "openai_subscription": lambda: ResponsesStream(require_completed=True),
        "anthropic": AnthropicStream,
        "gemini": GeminiStream,
    }[protocol]()
    first = last = None
    async for payload, arrived in _events(response):
        if payload == "[DONE]":
            break
        event = json.loads(payload)
        if event.get("error") or event.get("type") == "error":
            error = event.get("error") or event
            raise ResponseStreamError(error)
        if collector.add(event, on_text, on_phase):
            last = arrived
            if first is None:
                first = last
    if not collector.finished:
        raise ValueError("incomplete provider stream")
    timing = {}
    if first is not None and last is not None:
        timing["ttft_ms"] = (first - started) * 1000
        if last > first:
            timing["generation_seconds"] = last - first
    return collector.result(), timing
