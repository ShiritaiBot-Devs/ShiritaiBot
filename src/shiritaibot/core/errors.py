"""One readable line per exception, for logs, activity entries, the WebUI and the model.

A bare class name (``PublicError``, ``HTTPStatusError``) says nothing about what went wrong,
and a traceback or raw JSON body is noise. ``describe_error`` sits in between: the error kind
plus the facts needed to act on it (HTTP status, endpoint, the provider's own error message,
errno, ...), followed by the chain of underlying causes. ``raise PublicError(...) from None``
only hides the original error from tracebacks; it is still kept as ``__context__`` and is
reported here as the cause. Secrets are redacted and the result is length-bounded.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import httpx
else:
    try:
        import httpx
    except ModuleNotFoundError:  # desktop bootstrap loads dependencies.py before httpx is installed
        httpx = None

from shiritaibot.core.text import redact_secrets
from shiritaibot.i18n import t

# Outermost error plus at most this many underlying causes.
MAX_CAUSES = 3
DETAIL_LIMIT = 300
URL_SECRET = re.compile(
    r"(?i)([?&](?:key|api[_-]?key|token|access[_-]?token|secret|sig|signature|password)=)[^&#\s\"']+"
)
HTML_TITLE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")
HTML_TAG = re.compile(r"(?s)<[^>]+>")
# Fields providers use for a human-readable message, in order of preference.
MESSAGE_FIELDS = ("message", "msg", "error_description", "errmsg", "detail", "description", "title", "wording")
CODE_FIELDS = ("code", "type", "status", "errcode", "error_code", "retcode")


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _endpoint(request: httpx.Request | None) -> str:
    """Format the method, host, port and path without userinfo or query credentials."""
    if request is None:
        return ""
    url = request.url
    return f"{request.method} {url.netloc.decode('ascii')}{url.path if url.path != '/' else ''}"


def _request_of(exc: httpx.HTTPError) -> httpx.Request | None:
    try:
        return exc.request
    except RuntimeError:  # httpx raises when the error was created without a request
        return None


def _scalar(value: Any) -> str:
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return str(value).strip()
    return ""


def payload_detail(data: Any, depth: int = 0) -> str:
    """The ``[code] message`` a provider put in an error payload, or ""."""
    if depth > 3:
        return ""
    if isinstance(data, str):
        return data.strip()
    if isinstance(data, list):
        for item in data[:3]:
            if detail := payload_detail(item, depth + 1):
                return detail
        return ""
    if not isinstance(data, dict):
        return ""
    # Nested error objects (OpenAI, Anthropic, Gemini) win over the envelope.
    for key in ("error", "errors"):
        nested = data.get(key)
        if isinstance(nested, (dict, list)):
            if detail := payload_detail(nested, depth + 1):
                return detail
    message = ""
    for key in MESSAGE_FIELDS:
        value = data.get(key)
        if isinstance(value, (dict, list)):
            message = payload_detail(value, depth + 1)
        else:
            message = _scalar(value)
        if message:
            break
    if not message and isinstance(data.get("error"), str):
        message = data["error"].strip()
    code = next((_scalar(data.get(key)) for key in CODE_FIELDS if _scalar(data.get(key))), "")
    if code and message and code not in message:
        # Brackets rather than "code: message": "invalid_api_key: …" would look like a credential to redaction.
        return f"[{code}] {message}"
    return message or code


def body_detail(response: httpx.Response) -> str:
    """The error message from a response body: JSON error fields, an HTML title or text."""
    not_read = (httpx.ResponseNotRead,) if httpx is not None else ()
    try:
        text = response.text
    except (*not_read, UnicodeDecodeError, LookupError):
        return ""
    text = text.strip()
    if not text:
        return ""
    try:
        detail = payload_detail(json.loads(text))
    except ValueError:
        if "<html" in text[:500].lower() or "<!doctype" in text[:500].lower():
            title = HTML_TITLE.search(text)
            detail = HTML_TAG.sub(" ", title[1] if title else text)
        else:
            detail = text
    return _clip(detail, DETAIL_LIMIT)


def _describe_one(exc: BaseException, endpoint: bool = True) -> str:
    name = type(exc).__name__
    if httpx is not None and isinstance(exc, httpx.HTTPStatusError):
        response = exc.response
        head = f"HTTP {response.status_code}"
        if response.reason_phrase:
            head += f" {response.reason_phrase}"
        if endpoint and (where := _endpoint(_request_of(exc))):
            head += f" ({where})"
        detail = body_detail(response)
        return f"{head}: {detail}" if detail else head
    if httpx is not None and isinstance(exc, httpx.HTTPError):
        # Timeouts and transport errors: say what failed to connect, and where.
        message = _clip(str(exc), DETAIL_LIMIT)
        head = name
        if endpoint and (where := _endpoint(_request_of(exc))):
            head += f" ({where})"
        return f"{head}: {message}" if message and message != name else head
    # Public errors carry an already user-readable, localized message.
    from shiritaibot.core import PublicError

    if isinstance(exc, PublicError):
        return str(exc) or name
    # Streamed response failures (llm.streaming.ResponseStreamError) carry the event's error object.
    error = getattr(exc, "error", None)
    if isinstance(error, dict) and (detail := payload_detail(error)):
        return f"{name}: {_clip(detail, DETAIL_LIMIT)}"
    group = getattr(exc, "exceptions", None)
    if isinstance(exc, BaseExceptionGroup) and group:
        inner = t("logs.errorSeparator").join(_describe_one(item, endpoint) for item in group[:3])
        return f"{name}: {inner}"
    message = str(exc).strip()
    if isinstance(exc, KeyError) and message:
        message = t("logs.errorMissingKey", key=message)
    if not message or message == name:
        return name
    return f"{name}: {_clip(message, DETAIL_LIMIT)}"


def exception_causes(exc: BaseException):
    seen = {id(exc)}
    current = exc.__cause__ or exc.__context__
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def redact(text: str) -> str:
    return redact_secrets(URL_SECRET.sub(lambda m: m[1] + t("markers.redacted"), text))


def describe_error(exc: BaseException, limit: int = 600, *, endpoint: bool = True) -> str:
    """``what went wrong (cause: why)`` on one line; safe to log or show to the owner/model.

    ``endpoint=False`` leaves out the request method/host/path, for text that is posted into
    chats (group members need the error and its code, not which provider is configured).
    """
    head = _describe_one(exc, endpoint)
    causes: list[str] = []
    for cause in exception_causes(exc):
        if len(causes) == MAX_CAUSES:
            break
        text = _describe_one(cause, endpoint)
        # Wrappers often repeat the inner message; keep only what adds information.
        if text and text not in head and all(text not in seen for seen in causes):
            causes.append(text)
    text = head
    if causes:
        text = t("logs.errorCause", error=head, cause=t("logs.errorSeparator").join(causes))
    return _clip(redact(text), limit)
