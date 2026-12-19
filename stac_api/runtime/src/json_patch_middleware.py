"""Normalize collection JSON Patch bodies after PEP authorization.

stac-fastapi-pgstac accepts JSON Patch lists on PATCH /collections/{id}.
stac-auth-proxy's CQL2 transaction validator only Merge-Patches dict bodies,
so a JSON Patch list raises AttributeError before the STAC API can apply it.

This middleware runs after PEP, applies the JSON Patch to the stored
collection, and forwards the patched document as PUT so CQL2 validation and
the STAC update path can proceed. PEP still sees the original PATCH request.
"""

import json
import logging
import re
from collections.abc import Awaitable, Callable

import jsonpatch
from fastapi import Request
from stac_fastapi.types.errors import NotFoundError
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

_COLLECTION_PATH_RE = re.compile(r".*?/collections/([^/]+)$")

GetCollection = Callable[..., Awaitable[dict]]


async def _read_body(receive: Receive) -> bytes:
    """Read a complete HTTP request body from the ASGI receive stream."""
    body = b""
    more_body = True
    while more_body:
        message = await receive()
        if message["type"] == "http.disconnect":
            break
        if message["type"] == "http.request":
            body += message.get("body", b"")
            more_body = message.get("more_body", False)
    return body


def _replay_receive(body: bytes) -> Receive:
    """Return an ASGI receive callable that replays a fixed body."""

    async def receive() -> Message:
        return {"type": "http.request", "body": body, "more_body": False}

    return receive


def _headers_with_json_body(
    headers: list[tuple[bytes, bytes]], body: bytes
) -> list[tuple[bytes, bytes]]:
    """Replace content-type and content-length for a JSON body."""
    updated = [
        (key, value)
        for key, value in headers
        if key.lower() not in {b"content-type", b"content-length"}
    ]
    updated.append((b"content-type", b"application/json"))
    updated.append((b"content-length", str(len(body)).encode("latin-1")))
    return updated


class JsonPatchCollectionMiddleware:
    """Apply collection JSON Patch after authorization and before CQL2 checks."""

    def __init__(self, app: ASGIApp, get_collection: GetCollection):
        """Configure middleware with the STAC collection getter."""
        self.app = app
        self._get_collection = get_collection

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Rewrite JSON Patch collection requests into equivalent PUT updates."""
        if scope["type"] != "http" or scope.get("method") != "PATCH":
            await self.app(scope, receive, send)
            return

        path = scope.get("path") or ""
        match = _COLLECTION_PATH_RE.match(path)
        if not match:
            await self.app(scope, receive, send)
            return

        body = await _read_body(receive)
        try:
            payload = json.loads(body) if body else None
        except json.JSONDecodeError:
            await self.app(scope, _replay_receive(body), send)
            return

        if not isinstance(payload, list):
            await self.app(scope, _replay_receive(body), send)
            return

        request = Request(scope, receive=_replay_receive(body))
        collection_id = match.group(1)
        try:
            existing = await self._get_collection(collection_id, request=request)
            patched = jsonpatch.JsonPatch(payload).apply(existing)
        except NotFoundError:
            await self.app(scope, _replay_receive(body), send)
            return
        except jsonpatch.JsonPatchException as exc:
            logger.info(
                "Invalid JSON Patch for collection %s: %s",
                collection_id,
                exc,
            )
            response = JSONResponse(
                status_code=400,
                content={"detail": f"Invalid JSON Patch: {exc}"},
            )
            await response(scope, _replay_receive(body), send)
            return

        patched_body = json.dumps(patched).encode("utf-8")
        rewritten_scope = dict(scope)
        rewritten_scope["method"] = "PUT"
        rewritten_scope["headers"] = _headers_with_json_body(
            list(scope.get("headers", [])), patched_body
        )

        logger.debug(
            "Rewrote authorized JSON Patch for collection %s into PUT",
            collection_id,
        )
        await self.app(rewritten_scope, _replay_receive(patched_body), send)
