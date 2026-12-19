"""Normalize collection JSON Patch bodies for downstream middleware.

stac-auth-proxy's CQL2 transaction validator treats PATCH bodies as Merge Patch
objects. JSON Patch uses a list of operations, which that validator cannot
merge. This middleware applies the JSON Patch to the stored collection and
rewrites the request as a PUT of the patched document so authorization and
validation can proceed.
"""

import json
import logging
import re

import jsonpatch
from fastapi import Request
from stac_fastapi.types.errors import NotFoundError
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger(__name__)

_COLLECTION_PATH_RE = re.compile(r".*?/collections/([^/]+)$")


class JsonPatchCollectionMiddleware(BaseHTTPMiddleware):
    """Rewrite collection JSON Patch requests into equivalent PUT updates."""

    def __init__(self, app, get_collection):
        """Configure middleware with the STAC collection getter."""
        super().__init__(app)
        self._get_collection = get_collection

    async def dispatch(self, request: Request, call_next):
        """Apply JSON Patch operations before CQL2 Merge Patch validation."""
        if request.method != "PATCH":
            return await call_next(request)

        path = request.scope.get("path") or request.url.path
        match = _COLLECTION_PATH_RE.match(path)
        if not match:
            return await call_next(request)

        body = await request.body()
        if not body:
            return await call_next(request)

        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return await call_next(request)

        if not isinstance(payload, list):
            return await call_next(request)

        collection_id = match.group(1)
        try:
            existing = await self._get_collection(collection_id, request=request)
        except NotFoundError:
            return await call_next(request)

        patched = jsonpatch.JsonPatch(payload).apply(existing)
        patched_body = json.dumps(patched).encode("utf-8")

        request.scope["method"] = "PUT"
        request._body = patched_body
        headers = [
            (key, value)
            for key, value in request.scope.get("headers", [])
            if key.lower() not in {b"content-type", b"content-length"}
        ]
        headers.append((b"content-type", b"application/json"))
        headers.append((b"content-length", str(len(patched_body)).encode("latin-1")))
        request.scope["headers"] = headers

        logger.debug(
            "Rewrote JSON Patch for collection %s into PUT of patched document",
            collection_id,
        )
        return await call_next(request)
