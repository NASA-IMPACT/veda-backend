"""
Tenant Links Middleware for STAC API

This middleware detects tenant URLs and modifies the response to add tenant in the links
"""

import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse, urlunparse

from fastapi import FastAPI, Request
from stac_auth_proxy.utils.middleware import JsonResponseMiddleware
from stac_auth_proxy.utils.stac import get_links
from starlette.datastructures import Headers
from starlette.types import Scope

from .tenant_extraction_middleware import strip_root_path

logger = logging.getLogger(__name__)


@dataclass
class TenantLinksMiddleware(JsonResponseMiddleware):
    """
    Middleware adds tenant in the links in the response content
    """

    app: FastAPI
    json_content_type_expr: str = r"application/(geo\+)?json"

    def should_transform_response(self, request: Request, scope: Scope) -> bool:
        """Only transform responses with JSON content type."""
        return all(
            [
                re.match(
                    self.json_content_type_expr,
                    Headers(scope=scope).get("content-type", ""),
                ),
                # Only transform responses for requests that have an associated tenant
                hasattr(request.state, "tenant"),
            ]
        )

    def transform_json(self, data: dict[str, Any], request: Request) -> dict[str, Any]:
        """Update links in the response to include root_path."""
        # Get the client's actual base URL (accounting for load balancers/proxies)
        tenant = request.state.tenant
        root_path = request.scope.get("root_path", "")
        base_url = f"{request.url.scheme}://{request.url.netloc}{root_path}"
        for link in get_links(data):
            href = link.get("href", "")
            try:
                url_parsed = urlparse(href)
                path_without_root_path = strip_root_path(url_parsed.path, root_path)
                # Ignore links that aren't for this application
                # (e.g. other origin or prefix)
                if (
                    url_parsed.scheme != request.url.scheme
                    or url_parsed.netloc != request.url.netloc
                    or path_without_root_path is None
                ):
                    logger.debug(
                        "Ignoring link %r because it doesn't start with %r",
                        href,
                        base_url,
                    )
                    continue
                # /api/stac/collections -> /collections
                # /collections -> /api/stac/{tenant}/collections
                root = root_path.rstrip("/") if root_path else ""
                url_parsed = url_parsed._replace(
                    path=f"{root}/{tenant}{path_without_root_path}"
                )
                updated_href = urlunparse(url_parsed)
                logger.debug("Updated link %r to %r", link["href"], updated_href)
                link["href"] = updated_href
            except Exception as e:
                logger.error(
                    "Failed to parse link href %r, (ignoring): %s",
                    link.get("href"),
                    str(e),
                )
        return data
