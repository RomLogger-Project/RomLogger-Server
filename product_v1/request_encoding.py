"""Optional gzip request bodies for the telemetry batch endpoint (#148).

Contract: docs/interfaces/server_agent_wire_v1.md §4.6. The body is decoded before the
application sees it, so validation, authorization, hashing and ACKs work on the same JSON
as for an uncompressed request. Runs before authentication: both the encoded and the
decoded size are bounded, and decoding stops as soon as the limit is passed.
"""
import zlib

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request

from . import server_settings


def announced() -> bool:
    """On unless the owner turned it off (Web Console, or ROMLOGGER_ANNOUNCE_GZIP=false). Off
    stops the announcement, not the decoding: clients then go back to plain JSON, and gzip
    requests already on the way still succeed."""
    return server_settings.announce_gzip()


class BadGzip(Exception):
    pass


class DecodedTooLarge(Exception):
    pass


class GzipBody:
    """Decodes exactly one gzip member into at most ``limit`` bytes."""

    def __init__(self, limit: int):
        self._limit = limit
        self._decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        self._out = bytearray()

    @property
    def size(self) -> int:
        return len(self._out)

    def feed(self, data: bytes) -> None:
        try:
            # One byte of headroom tells "exactly the limit" from "more than the limit".
            self._out += self._decoder.decompress(data, self._limit + 1 - self.size)
        except zlib.error as exc:
            raise BadGzip from exc
        if self.size > self._limit:
            raise DecodedTooLarge
        if self._decoder.unused_data:
            raise BadGzip  # a second member or trailing bytes

    def finish(self) -> bytes:
        if not self._decoder.eof:  # truncated, or the checksum has not been verified
            raise BadGzip
        return bytes(self._out)


class GzipRequestMiddleware:
    def __init__(self, app, path: str, max_bytes: int, error_response):
        self.app = app
        self.path = path
        self.max_bytes = max_bytes
        self.error_response = error_response

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != self.path:
            return await self.app(scope, receive, send)

        async def announce(message):
            # RFC 9110 §12.5.3: request codings this resource accepts.
            if message["type"] == "http.response.start" and await run_in_threadpool(announced):
                MutableHeaders(scope=message)["Accept-Encoding"] = "gzip"
            await send(message)

        async def refuse(status, code, message):
            response = self.error_response(Request(scope), status, code, message)
            await response(scope, receive, announce)

        headers = Headers(scope=scope)
        encoding = ",".join(headers.getlist("content-encoding")).strip().lower()
        if encoding in ("", "identity"):
            return await self.app(scope, receive, announce)
        if encoding not in ("gzip", "x-gzip"):
            return await refuse(415, "UNSUPPORTED_CONTENT_ENCODING",
                                "Only gzip request encoding is supported")

        body, received, more = GzipBody(self.max_bytes), 0, True
        try:
            while more:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                received += len(chunk)
                if received > self.max_bytes:
                    raise DecodedTooLarge
                if chunk:
                    body.feed(chunk)
                more = message.get("more_body", False)
            decoded = body.finish()
        except DecodedTooLarge:
            return await refuse(413, "PAYLOAD_TOO_LARGE", "Maximum batch body size exceeded")
        except BadGzip:
            return await refuse(400, "INVALID_CONTENT_ENCODING",
                                "The request body is not one complete gzip member")

        delivered = False

        async def replay():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": decoded, "more_body": False}

        kept = [(k, v) for k, v in scope["headers"]
                if k not in (b"content-encoding", b"content-length", b"transfer-encoding")]
        kept.append((b"content-length", str(len(decoded)).encode()))
        await self.app({**scope, "headers": kept}, replay, announce)
