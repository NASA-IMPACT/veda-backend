"""Unit tests for TenantLinksMiddleware"""

from typing import Any

from fastapi import FastAPI
from src.tenant_links_middleware import TenantLinksMiddleware
from starlette.requests import Request


def _tenant_request(root_path: str = "/api/stac", tenant: str = "veda") -> Request:
    """Build a request that already has a tenant on state."""
    path = (
        f"{root_path}/{tenant}/collections" if root_path else f"/{tenant}/collections"
    )
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(b"host", b"host")],
        "client": ("127.0.0.1", 123),
        "server": ("host", 443),
        "root_path": root_path,
    }
    request = Request(scope)
    request.state.tenant = tenant
    return request


def _transform_hrefs(hrefs: list[str], root_path: str = "/api/stac") -> list[str]:
    """Rewrite hrefs through TenantLinksMiddleware and return the results."""
    middleware = TenantLinksMiddleware(app=FastAPI())
    request = _tenant_request(root_path=root_path)
    data = {"links": [{"rel": "self", "href": href} for href in hrefs]}
    transformed = middleware.transform_json(data, request)
    return [link["href"] for link in transformed["links"]]


def test_does_not_rewrite_links_that_only_share_base_url_prefix():
    """Links under a sibling path such as /api/stac-browser stay unchanged"""
    hrefs = [
        "https://host/api/stac-browser",
        "https://host/api/stac-browser/",
        "https://host/api/stac-browser/collections",
    ]
    assert _transform_hrefs(hrefs) == hrefs


def test_rewrites_exact_base_url_and_child_paths():
    """Exact base_url and child paths still receive the tenant prefix"""
    rewritten = _transform_hrefs(
        [
            "https://host/api/stac",
            "https://host/api/stac/",
            "https://host/api/stac/collections",
        ]
    )
    assert rewritten == [
        "https://host/api/stac/veda",
        "https://host/api/stac/veda/",
        "https://host/api/stac/veda/collections",
    ]


def test_empty_root_path_still_rewrites_same_origin_links():
    """Empty root_path still inserts the tenant into same-origin links"""
    rewritten = _transform_hrefs(
        ["https://host/collections"],
        root_path="",
    )
    assert rewritten == ["https://host/veda/collections"]
