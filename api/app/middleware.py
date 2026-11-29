from __future__ import annotations

import ipaddress
import json
import logging
import time
from uuid import uuid4

from api.app.limiting import RateLimitError, RateLimiter

request_logger = logging.getLogger("api.request")

from starlette.types import ASGIApp, Message, Receive, Scope, Send


class BoundaryMiddleware:
    def __init__(self, app: ASGIApp, settings):
        self.app = app
        self.settings = settings
        self.networks = tuple(ipaddress.ip_network(value, strict=False) for value in settings.ip_allowlist)
        self.ip_limiter = RateLimiter(settings.ip_rate_limit, settings.rate_window_seconds)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.monotonic()
        status_code = 500

        async def send_with_headers(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = list(message.get("headers", []))
                headers.extend([
                    (b"x-request-id", request_id.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"cache-control", b"no-store"),
                ])
                message["headers"] = headers
            await send(message)

        async def reject(status: int, code: str, message: str) -> None:
            body = json.dumps({"success": False, "error": {"code": code, "message": message}, "meta": {"request_id": request_id}}).encode()
            await send_with_headers({
                "type": "http.response.start",
                "status": status,
                "headers": [(b"content-type", b"application/json; charset=utf-8"), (b"content-length", str(len(body)).encode())],
            })
            await send_with_headers({"type": "http.response.body", "body": body})

        client_host = (scope.get("client") or (None, None))[0]
        try:
            self.ip_limiter.check(client_host or "unknown")
        except RateLimitError:
            await reject(429, "RATE_LIMITED", "Rate limit exceeded")
            return
        if self.networks:
            try:
                address = ipaddress.ip_address(client_host)
            except ValueError:
                await reject(403, "IP_NOT_ALLOWED", "Client address is not allowed")
                return
            if not any(address in network for network in self.networks):
                await reject(403, "IP_NOT_ALLOWED", "Client address is not allowed")
                return

        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")
        if content_length:
            try:
                if int(content_length) > self.settings.max_request_bytes:
                    await reject(413, "REQUEST_TOO_LARGE", "Request body exceeds configured limit")
                    return
            except ValueError:
                await reject(400, "INVALID_REQUEST", "Invalid content length")
                return

        body = bytearray()
        more_body = True
        while more_body:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > self.settings.max_request_bytes:
                await reject(413, "REQUEST_TOO_LARGE", "Request body exceeds configured limit")
                return
            more_body = message.get("more_body", False)

        sent = False

        async def replay_body() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        await self.app(scope, replay_body, send_with_headers)
        request_logger.info(json.dumps({
            "request_id": request_id,
            "method": scope["method"],
            "path": scope["path"],
            "status": status_code,
            "duration_ms": round((time.monotonic() - started) * 1000, 2),
        }, separators=(",", ":")))
