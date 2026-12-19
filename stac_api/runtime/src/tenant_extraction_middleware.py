"""
Tenant Filter Middleware for STAC API

This middleware detects tenant URLs and modifies the request to add CQL2 filters
for tenant filtering
"""

import logging
from dataclasses import dataclass, field

from fastapi import FastAPI, Request
from starlette.types import Receive, Scope, Send

logger = logging.getLogger(__name__)


def strip_root_path(path: str, root_path: str) -> str | None:
    """Strip ``root_path`` from ``path`` only on a path-segment boundary.

    Returns the path relative to ``root_path`` (``""`` for an exact match,
    otherwise a string that starts with ``/``). Returns ``None`` when
    ``root_path`` is set and ``path`` is not the root or a child path of it,
    so ``/api/stac`` does not match ``/api/stac-browser``. An empty
    ``root_path`` leaves ``path`` unchanged.
    """
    if not root_path:
        return path

    root = root_path.rstrip("/")
    if path == root:
        return ""
    if path.startswith(f"{root}/"):
        return path[len(root) :]
    return None


@dataclass(frozen=True)
class TenantExtractionMiddleware:
    """
    Middleware that detects tenant URLs and stores it in the request state

    This middleware:
    - detects URLs like /api/stac/{tenant}/collections
    - extracts the tenant from the URL path
    - removes the tenant from the URL path
    """

    app: FastAPI
    standard_endpoints: set[str] = field(
        default_factory=lambda: {
            "collections",
            "conformance",
            "search",
            "queryables",
            "openapi.json",
            "docs",
            "health",
            "ping",
            "index.html",
            "_mgmt",
        }
    )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Extract tenant from path"""
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        root_path = scope.get("root_path", "")

        original_path = scope["path"]
        paths_keep_trailing_slash = {"/", root_path}
        if root_path and not root_path.endswith("/"):
            paths_keep_trailing_slash.add(f"{root_path}/")

        if (
            original_path.endswith("/")
            and original_path not in paths_keep_trailing_slash
        ):
            logger.debug(f"{original_path=}")
            scope["path"] = original_path.rstrip("/")
            logger.debug(f"Removed trailing slash so now path is {scope['path']}")

        request = Request(scope)

        tenant = self._extract_tenant_from_path(request)

        if not tenant:
            logger.debug("No tenant extracted from %s", request.url.path)
            return await self.app(scope, receive, send)

        logger.debug("Extracted tenant is %s", tenant)
        request.state.tenant = tenant

        logger.debug(
            f"Tenant access: {tenant} for {request.method} {request.url.path}",
            extra={
                "tenant": tenant,
                "method": request.method,
                "path": request.url.path if tenant else None,
            },
        )

        logger.debug("Removing tenant %s from path %r", tenant, request.url.path)
        root = root_path.rstrip("/") if root_path else ""
        tenant_prefix = f"{root}/{tenant}"
        path = request.url.path
        if path == tenant_prefix or path.startswith(f"{tenant_prefix}/"):
            scope["path"] = f"{root}{path[len(tenant_prefix) :]}"
        else:
            scope["path"] = path[len(f"/{tenant}") :]
        logger.debug("New path is %s", scope["path"])

        return await self.app(scope, receive, send)

    def _extract_tenant_from_path(self, request: Request) -> str | None:
        """Extracts the tenant identifier from the URL"""
        root_path = request.scope.get("root_path", "")
        path = strip_root_path(request.url.path, root_path)
        if path is None:
            logger.debug(
                "Skipping tenant processing for path outside root_path %s: %s",
                root_path,
                request.url.path,
            )
            return None
        logger.info("Attempting to extract tenant from request path %s", path)

        # 1. test if first portion of path is in array of known endpoints
        first_part = path.lstrip("/").split("/")[0]
        if not first_part or first_part in self.standard_endpoints:
            logger.debug(
                "Skipping tenant processing for standard endpoint: %s",
                first_part,
            )
            # 2. first part is a standard endpoint, no tenant
            return None

        # 3. first_part is a tenant, return it
        return first_part
