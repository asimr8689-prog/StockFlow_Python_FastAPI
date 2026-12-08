"""Body-size limit for requests that arrive without a Content-Length (chunked uploads)."""

import asyncio
import json

import pytest
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.middleware.body_size import BodySizeLimitMiddleware

LIMIT = 10


async def _read_body(receive: Receive) -> bytes:
    body = b""
    more = True
    while more:
        message = await receive()
        body += message.get("body", b"")
        more = message.get("more_body", False)
    return body


async def _respond(send: Send, status: int, body: bytes) -> None:
    await send({"type": "http.response.start", "status": status, "headers": []})
    await send({"type": "http.response.body", "body": body})


async def _echo_app(scope: Scope, receive: Receive, send: Send) -> None:
    await _respond(send, 200, await _read_body(receive))


async def _catch_all_app(scope: Scope, receive: Receive, send: Send) -> None:
    """Behaves like FastAPI, which turns any body-reading error into a 400."""
    try:
        body = await _read_body(receive)
    except Exception:
        await _respond(send, 400, b"error parsing the body")
        return
    await _respond(send, 200, body)


async def _wrapping_app(scope: Scope, receive: Receive, send: Send) -> None:
    try:
        await _read_body(receive)
    except Exception as exc:
        raise RuntimeError("wrapped") from exc


def _call(app: ASGIApp, chunks: list[bytes]) -> tuple[int, bytes]:
    incoming: list[Message] = [
        {"type": "http.request", "body": chunk, "more_body": index < len(chunks) - 1}
        for index, chunk in enumerate(chunks)
    ]
    sent: list[Message] = []

    async def receive() -> Message:
        return incoming.pop(0)

    async def send(message: Message) -> None:
        sent.append(message)

    middleware = BodySizeLimitMiddleware(app, max_bytes=LIMIT)
    asyncio.run(middleware({"type": "http", "headers": []}, receive, send))

    starts = [m for m in sent if m["type"] == "http.response.start"]
    assert len(starts) == 1
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return starts[0]["status"], body


@pytest.mark.parametrize("app", [_echo_app, _catch_all_app, _wrapping_app])
def test_oversized_chunked_body_gets_413(app: ASGIApp) -> None:
    status, body = _call(app, [b"x" * 6, b"x" * 6])
    assert status == 413
    assert json.loads(body)["error"]["code"] == "payload_too_large"


def test_body_at_the_limit_passes_through() -> None:
    assert _call(_catch_all_app, [b"x" * 5, b"x" * 5]) == (200, b"x" * LIMIT)


def test_unrelated_app_errors_are_not_swallowed() -> None:
    async def broken_app(scope: Scope, receive: Receive, send: Send) -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        _call(broken_app, [b"ok"])
