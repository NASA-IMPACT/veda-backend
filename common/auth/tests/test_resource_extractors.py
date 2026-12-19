"""Tests for resource extractors"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException, Request
from veda_auth.resource_extractors import (
    STAC_COLLECTION_PUBLIC,
    STAC_COLLECTION_TEMPLATE,
    STAC_ITEM_PUBLIC,
    STAC_ITEM_TEMPLATE,
    _extract_collection_resource_id_from_post_body,
    _extract_tenant_from_body,
    extract_ingest_resource_id,
    extract_stac_resource_id,
)


def _request(path: str, method: str = "GET") -> MagicMock:
    request = MagicMock(spec=Request)
    request.url.path = path
    request.scope = {"path": path}
    request.method = method
    request.app = SimpleNamespace(state=SimpleNamespace())
    return request


def _request_with_resolver(
    path: str,
    method: str,
    tenant: str | None,
    *,
    side_effect: Exception | None = None,
) -> tuple[MagicMock, AsyncMock]:
    """Build a request whose app resolves stored collection tenant."""
    request = _request(path, method)
    resolver = AsyncMock(return_value=tenant, side_effect=side_effect)
    request.app = SimpleNamespace(
        state=SimpleNamespace(collection_tenant_resolver=resolver)
    )
    return request, resolver


class TestExtractTenantFromBody:
    """Tests for _extract_tenant_from_body function"""

    def test_extract_tenant(self):
        """Test extracting tenant from body"""
        body_data = {"eic:tenant": "test-tenant", "id": "test-collection"}
        result = _extract_tenant_from_body(body_data)
        assert result == "test-tenant"

    def test_extract_tenant_custom_field(self):
        """Test extracting tenant with custom field name"""
        body_data = {"custom_tenant_field": "test-tenant"}
        result = _extract_tenant_from_body(
            body_data, tenant_field="custom_tenant_field"
        )
        assert result == "test-tenant"

    def test_no_tenant_in_body(self):
        """Test when tenant is not present in body"""
        body_data = {"id": "test-collection", "type": "Collection"}
        result = _extract_tenant_from_body(body_data)
        assert result is None

    def test_empty_body(self):
        """Test with empty body"""
        body_data = {}
        result = _extract_tenant_from_body(body_data)
        assert result is None


class TestExtractCollectionResourceIdFromPostBody:
    """Tests for _extract_collection_resource_id_from_post_body function"""

    @pytest.mark.asyncio
    async def test_extract_with_tenant(self):
        """Test extracting resource ID when tenant is present in body"""
        body_data = {"eic:tenant": "test-tenant", "id": "test-collection"}
        test_body = json.dumps(body_data).encode("utf-8")

        request = MagicMock(spec=Request)
        request.body = AsyncMock(return_value=test_body)

        result = await _extract_collection_resource_id_from_post_body(request)
        assert result == STAC_COLLECTION_TEMPLATE.format("test-tenant")

    @pytest.mark.asyncio
    async def test_extract_without_tenant(self):
        """
        Test extracting resource ID when tenant is not present (defaults to public).
        """
        body_data = {"id": "test-collection", "type": "Collection"}
        test_body = json.dumps(body_data).encode("utf-8")

        request = MagicMock(spec=Request)
        request.body = AsyncMock(return_value=test_body)

        result = await _extract_collection_resource_id_from_post_body(request)
        assert result == STAC_COLLECTION_PUBLIC

    @pytest.mark.asyncio
    async def test_extract_with_empty_body(self):
        """Test extracting resource ID with empty body raises HTTPException 400"""
        request = MagicMock(spec=Request)
        request.body = AsyncMock(return_value=b"")

        with pytest.raises(HTTPException) as exc_info:
            await _extract_collection_resource_id_from_post_body(request)
        assert exc_info.value.status_code == 400
        assert "empty body" in exc_info.value.detail.lower()

    @pytest.mark.asyncio
    async def test_extract_with_invalid_json(self):
        """Test extracting resource ID with invalid JSON, also returns None"""
        request = MagicMock(spec=Request)
        request.body = AsyncMock(return_value=b"invalid json")

        result = await _extract_collection_resource_id_from_post_body(request)
        assert result is None


class TestExtractStacResourceId:
    """Tests for extract_stac_resource_id function"""

    @pytest.mark.asyncio
    async def test_get_collection_with_tenant(self):
        """Test extracting resource ID for GET collection with tenant"""
        request = _request("/collections/test-collection", "GET")
        request.state.tenant = "test-tenant"

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_TEMPLATE.format("test-tenant")

    @pytest.mark.asyncio
    async def test_get_collection_without_tenant(self):
        """
        Test extracting resource ID for GET collection without tenant
        (defaults to public)
        """
        request = _request("/collections/test-collection", "GET")
        request.state = MagicMock()
        delattr(request.state, "tenant")

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_PUBLIC

    @pytest.mark.asyncio
    async def test_put_collection_uses_stored_tenant_not_body(self):
        """PUT /collections/{id} authorizes against the stored collection tenant"""
        request, resolver = _request_with_resolver(
            "/collections/test-collection", "PUT", "stored-tenant"
        )
        request.body = AsyncMock(
            return_value=json.dumps(
                {"eic:tenant": "attacker-tenant", "id": "test-collection"}
            ).encode("utf-8")
        )

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_TEMPLATE.format("stored-tenant")
        resolver.assert_awaited_once_with(request, "test-collection")

    @pytest.mark.asyncio
    async def test_patch_merge_without_tenant_uses_stored_tenant(self):
        """Merge Patch without tenant still authorizes against stored tenant"""
        request, resolver = _request_with_resolver(
            "/collections/test-collection", "PATCH", "stored-tenant"
        )
        request.body = AsyncMock(
            return_value=json.dumps({"description": "Updated"}).encode("utf-8")
        )

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_TEMPLATE.format("stored-tenant")
        resolver.assert_awaited_once_with(request, "test-collection")

    @pytest.mark.asyncio
    async def test_patch_json_patch_list_uses_stored_tenant(self):
        """JSON Patch list bodies authorize against stored tenant"""
        request, resolver = _request_with_resolver(
            "/collections/test-collection", "PATCH", "stored-tenant"
        )
        request.body = AsyncMock(
            return_value=json.dumps(
                [{"op": "replace", "path": "/description", "value": "Updated"}]
            ).encode("utf-8")
        )

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_TEMPLATE.format("stored-tenant")
        resolver.assert_awaited_once_with(request, "test-collection")

    @pytest.mark.asyncio
    async def test_put_collection_without_stored_tenant_falls_back_to_public(self):
        """Stored collections without a tenant property use the public resource"""
        request, resolver = _request_with_resolver(
            "/collections/test-collection", "PUT", None
        )

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_PUBLIC
        resolver.assert_awaited_once_with(request, "test-collection")

    @pytest.mark.asyncio
    async def test_patch_collection_without_stored_tenant_falls_back_to_public(self):
        """PATCH falls back to public when the stored collection has no tenant"""
        request, _resolver = _request_with_resolver(
            "/collections/test-collection", "PATCH", None
        )

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_PUBLIC

    @pytest.mark.asyncio
    async def test_put_patch_ignore_body_tenant_for_other_tenant_collection(self):
        """Body tenant cannot override the stored collection tenant"""
        request, resolver = _request_with_resolver(
            "/collections/victim-collection", "PATCH", "owner-tenant"
        )
        request.body = AsyncMock(
            return_value=json.dumps({"eic:tenant": "attacker-tenant"}).encode("utf-8")
        )

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_TEMPLATE.format("owner-tenant")
        resolver.assert_awaited_once_with(request, "victim-collection")

    @pytest.mark.asyncio
    async def test_put_collection_missing_resolver_returns_none(self):
        """PUT/PATCH fail closed when the stored-collection resolver is missing"""
        request = _request("/collections/test-collection", "PUT")

        result = await extract_stac_resource_id(request)
        assert result is None

    @pytest.mark.asyncio
    async def test_put_collection_resolver_error_returns_none(self):
        """Resolver failures fail closed instead of trusting the request body"""
        request, _resolver = _request_with_resolver(
            "/collections/test-collection",
            "PATCH",
            None,
            side_effect=RuntimeError("db unavailable"),
        )
        request.body = AsyncMock(
            return_value=json.dumps({"eic:tenant": "attacker-tenant"}).encode("utf-8")
        )

        result = await extract_stac_resource_id(request)
        assert result is None

    @pytest.mark.asyncio
    async def test_put_collections_without_id_is_not_extracted(self):
        """PUT /collections is not a collection-id route"""
        request = _request("/collections", "PUT")
        request.body = AsyncMock(
            return_value=json.dumps(
                {"eic:tenant": "test-tenant", "id": "test-collection"}
            ).encode("utf-8")
        )

        result = await extract_stac_resource_id(request)
        assert result is None

    @pytest.mark.asyncio
    async def test_delete_collection_still_uses_url_tenant(self):
        """DELETE /collections/{id} still uses URL tenant, not stored lookup"""
        request = _request("/collections/test-collection", "DELETE")
        request.state.tenant = "url-tenant"
        resolver = AsyncMock(return_value="stored-tenant")
        request.app = SimpleNamespace(
            state=SimpleNamespace(collection_tenant_resolver=resolver)
        )

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_TEMPLATE.format("url-tenant")
        resolver.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_post_collections_create_with_tenant_in_body(self):
        """
        Test extracting resource ID for STAC POST /collections
        (create, from transactions enabled) with tenant in body
        """
        body_data = {"eic:tenant": "test-tenant", "id": "new-collection"}
        test_body = json.dumps(body_data).encode("utf-8")

        request = _request("/collections", "POST")
        request.body = AsyncMock(return_value=test_body)

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_TEMPLATE.format("test-tenant")

    @pytest.mark.asyncio
    async def test_post_collections_create_without_tenant_in_body(self):
        """
        Test extracting resource ID for STAC POST /collections
        (create, from transactions enabled) without tenant (defaults to public)
        """
        body_data = {"id": "new-collection", "type": "Collection"}
        test_body = json.dumps(body_data).encode("utf-8")

        request = _request("/collections", "POST")
        request.body = AsyncMock(return_value=test_body)

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_PUBLIC

    @pytest.mark.asyncio
    async def test_get_item_with_tenant(self):
        """Test extracting resource ID for GET item with tenant"""
        request = _request("/collections/test-collection/items/test-item", "GET")
        request.state.tenant = "test-tenant"

        result = await extract_stac_resource_id(request)
        assert result == STAC_ITEM_TEMPLATE.format("test-tenant")

    @pytest.mark.asyncio
    async def test_put_item_still_uses_url_tenant(self):
        """Item PUT still uses URL tenant and does not consult collection resolver"""
        request = _request("/collections/test-collection/items/test-item", "PUT")
        request.state.tenant = "test-tenant"
        resolver = AsyncMock(return_value="stored-tenant")
        request.app = SimpleNamespace(
            state=SimpleNamespace(collection_tenant_resolver=resolver)
        )

        result = await extract_stac_resource_id(request)
        assert result == STAC_ITEM_TEMPLATE.format("test-tenant")
        resolver.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_get_item_without_tenant(self):
        """Item routes without URL tenant still fall back to the public item resource"""
        request = _request("/collections/test-collection/items/test-item", "GET")
        request.state = SimpleNamespace()

        result = await extract_stac_resource_id(request)
        assert result == STAC_ITEM_PUBLIC

    @pytest.mark.asyncio
    async def test_post_items_with_tenant(self):
        """Test extracting resource ID for POST items with tenant"""
        request = _request("/collections/test-collection/items", "POST")
        request.state.tenant = "test-tenant"

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_TEMPLATE.format("test-tenant")

    @pytest.mark.asyncio
    async def test_post_bulk_items_with_tenant(self):
        """Test extracting resource ID for POST bulk_items with tenant"""
        request = _request("/collections/test-collection/bulk_items", "POST")
        request.state.tenant = "test-tenant"

        result = await extract_stac_resource_id(request)
        assert result == STAC_COLLECTION_TEMPLATE.format("test-tenant")


class TestExtractIngestResourceId:
    """Test Ingest API resource ID extraction"""

    async def test_delete_collection_returns_collection_id(self):
        """DELETE /collections/{id} should return collection-specific resource ID"""
        request = _request("/collections/test-collection", "DELETE")
        request.state.tenant = "test-tenant"

        resource_id = await extract_ingest_resource_id(request)
        assert resource_id == "collection:test-collection"
