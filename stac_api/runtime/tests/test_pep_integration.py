"""Integration tests for PEP middleware"""

import copy
import importlib
import os
import uuid
from unittest.mock import MagicMock, patch

import pytest
import src.app
import src.config
from httpx import ASGITransport, AsyncClient
from stac_fastapi.pgstac.db import close_db_connection, connect_to_db
from veda_auth.keycloak_client import PermissionDeniedError, ResourceNotFoundError

from .conftest import VALID_ITEM

VALID_COLLECTION_TEMPLATE = {
    "type": "Collection",
    "title": "Test Collection for PEP",
    "links": [],
    "description": "Integration test collection for PEP middleware",
    "extent": {
        "spatial": {"bbox": [[-180, -90, 180, 90]]},
        "temporal": {"interval": [["2020-01-01T00:00:00Z", None]]},
    },
    "license": "MIT",
    "stac_version": "1.0.0",
}

ROOT_PATH = "/api/stac"
COLLECTIONS_ENDPOINT = f"{ROOT_PATH}/collections"


MOCK_KEYCLOAK_SECRET = {
    "id": "test-uma-client",
    "secret": "test-uma-secret",
}


@pytest.fixture(autouse=True)
def pep_environ():
    """Set UMA and transaction env vars for PEP middleware tests"""
    os.environ["VEDA_STAC_KEYCLOAK_UMA_RESOURCE_SERVER_CLIENT_SECRET_NAME"] = (
        "test/keycloak-uma-secret"
    )
    os.environ["VEDA_STAC_OPENID_CONFIGURATION_URL"] = (
        "https://auth.example.com/realms/test-realm/.well-known/openid-configuration"
    )
    os.environ["VEDA_STAC_ENABLE_TRANSACTIONS"] = "True"
    os.environ["VEDA_STAC_ENABLE_STAC_AUTH_PROXY"] = "True"
    os.environ["VEDA_STAC_ROOT_PATH"] = ROOT_PATH
    yield
    os.environ.pop("VEDA_STAC_KEYCLOAK_UMA_RESOURCE_SERVER_CLIENT_SECRET_NAME", None)
    os.environ.pop("VEDA_STAC_ENABLE_TRANSACTIONS", None)
    os.environ.pop("VEDA_STAC_ENABLE_STAC_AUTH_PROXY", None)
    os.environ.pop("VEDA_STAC_ROOT_PATH", None)


@pytest.fixture
def mock_pdp_client():
    """A mock PDP client with mocked check_permission"""
    client = MagicMock()
    client.check_permission = MagicMock(return_value=True)
    return client


@pytest.fixture
async def pep_app(mock_pdp_client):
    """Load the STAC app with PEP and PDP client mocks"""

    # clear config cache and reload so we get root_path/transactions from pep_environ
    src.config.ApiSettings.cache_clear()
    importlib.reload(src.config)

    with (
        patch("src.config.get_secret_dict", return_value=MOCK_KEYCLOAK_SECRET),
        patch(
            "veda_auth.keycloak_client.KeycloakPDPClient", return_value=mock_pdp_client
        ),
    ):
        # reload with mocked dependencies
        importlib.reload(src.app)
        app = src.app.app

        await connect_to_db(app, add_write_connection_pool=True)
        yield app
        await close_db_connection(app)

    # restore original module
    src.config.ApiSettings.cache_clear()
    importlib.reload(src.config)


@pytest.fixture
async def pep_client(pep_app):
    """PEP client for testing"""
    async with AsyncClient(
        transport=ASGITransport(app=pep_app), base_url="http://test"
    ) as client:
        yield client


def _collection(tenant: str | None = None) -> dict:
    """Build a valid STAC collection"""
    body = dict(VALID_COLLECTION_TEMPLATE)
    body["id"] = f"pep-test-{uuid.uuid4().hex[:8]}"
    if tenant:
        body["eic:tenant"] = tenant
    return body


def _item(collection_id: str, item_id: str | None = None) -> dict:
    """Build a STAC item"""
    item_id_value = item_id or f"pep-item-{uuid.uuid4().hex[:8]}"
    item = copy.deepcopy(VALID_ITEM)
    item["id"] = item_id_value
    item["collection"] = collection_id
    return item


AUTH_HEADERS = {"Authorization": "Bearer fake-valid-token"}


class TestPEPIntegration:
    """Integration tests for PEP middleware for POST /collections endpoint"""

    @pytest.mark.asyncio
    async def test_post_collection_no_token_returns_401(self, pep_client):
        """POST /collections without Authorization header should return 401"""
        response = await pep_client.post(COLLECTIONS_ENDPOINT, json=_collection())
        assert response.status_code == 401
        assert response.headers.get("www-authenticate") == "Bearer"

    @pytest.mark.asyncio
    async def test_post_collection_authorized_succeeds(
        self, pep_client, mock_pdp_client
    ):
        """POST /collections with valid Bearer"""
        mock_pdp_client.check_permission.return_value = True
        collection = _collection()

        response = await pep_client.post(
            COLLECTIONS_ENDPOINT,
            json=collection,
            headers={"Authorization": "Bearer fake-valid-token"},
        )
        mock_pdp_client.check_permission.assert_called_once()
        call_kwargs = mock_pdp_client.check_permission.call_args

        assert response.status_code == 201
        assert call_kwargs.kwargs.get("access_token") == "fake-valid-token"
        assert call_kwargs.kwargs.get("scope") == "create"

        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            headers={"Authorization": "Bearer fake-valid-token"},
        )

    @pytest.mark.asyncio
    async def test_post_collection_denied_returns_403(
        self, pep_client, mock_pdp_client
    ):
        """POST /collections with valid Bearer where PDP denies with 403"""
        mock_pdp_client.check_permission.side_effect = PermissionDeniedError(
            resource_id="stac:collection:test", scope="create"
        )

        response = await pep_client.post(
            COLLECTIONS_ENDPOINT,
            json=_collection(),
            headers={"Authorization": "Bearer fake-valid-token"},
        )
        assert response.status_code == 403
        assert "do not have permission" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_post_collection_pdp_error_returns_502(
        self, pep_client, mock_pdp_client
    ):
        """POST /collections where PDP raises 502"""
        mock_pdp_client.check_permission.side_effect = Exception("Keycloak Unavailable")

        response = await pep_client.post(
            COLLECTIONS_ENDPOINT,
            json=_collection(),
            headers={"Authorization": "Bearer fake-valid-token"},
        )
        assert response.status_code == 502
        assert "Authorization service" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_post_collection_with_tenant_uses_tenant_resource(
        self, pep_client, mock_pdp_client
    ):
        """
        POST /collections with tenant in body
        and PDP called with tenant resource ID
        """
        mock_pdp_client.check_permission.return_value = True
        collection = _collection(tenant="veda")

        response = await pep_client.post(
            COLLECTIONS_ENDPOINT,
            json=collection,
            headers={"Authorization": "Bearer fake-valid-token"},
        )
        assert response.status_code == 201

        call_kwargs = mock_pdp_client.check_permission.call_args
        resource_id = call_kwargs.kwargs.get("resource_id")
        assert resource_id == "stac:collection:veda:*"

        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            headers={"Authorization": "Bearer fake-valid-token"},
        )

    @pytest.mark.asyncio
    async def test_post_collection_without_tenant_uses_public_resource(
        self, pep_client, mock_pdp_client
    ):
        """
        POST /collections without tenant in body
        so PDP is called with public resource ID
        """
        mock_pdp_client.check_permission.return_value = True
        collection = _collection()

        response = await pep_client.post(
            COLLECTIONS_ENDPOINT,
            json=collection,
            headers={"Authorization": "Bearer fake-valid-token"},
        )
        assert response.status_code == 201

        call_kwargs = mock_pdp_client.check_permission.call_args
        resource_id = call_kwargs.kwargs.get("resource_id")
        assert resource_id == "stac:collection:public:*"

        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            headers={"Authorization": "Bearer fake-valid-token"},
        )

    @pytest.mark.asyncio
    async def test_post_collection_nonexistent_tenant_returns_404(
        self, pep_client, mock_pdp_client
    ):
        """
        POST /collections with a tenant that doesn't exist in Keycloak should return 404
        """
        mock_pdp_client.check_permission.side_effect = ResourceNotFoundError(
            resource_id="stac:collection:nonexistent-tenant:*"
        )

        response = await pep_client.post(
            COLLECTIONS_ENDPOINT,
            json=_collection(tenant="nonexistent-tenant"),
            headers={"Authorization": "Bearer fake-valid-token"},
        )
        assert response.status_code == 404
        assert "does not exist" in response.json()["detail"]
        assert "nonexistent-tenant" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_get_collections_not_affected_by_pep(self, pep_client):
        """
        GET /collections should not be intercepted by PEP
        (because its not a protected route)
        """
        response = await pep_client.get(COLLECTIONS_ENDPOINT)
        assert response.status_code == 200


class TestPEPCollectionUpdateDelete:
    """PEP for PUT/PATCH/DELETE collection"""

    @pytest.mark.asyncio
    async def test_put_collection_no_token_returns_401(
        self, pep_client, mock_pdp_client
    ):
        """PUT /collections/{id} without token returns 401"""
        collection = _collection()
        # Create collection, then try to update it without token
        await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        response = await pep_client.put(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            json=collection,
        )
        # Should fail with 401
        assert response.status_code == 401
        # Cleanup
        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_put_collection_authorized_succeeds(
        self, pep_client, mock_pdp_client
    ):
        """PUT /collections/{id} with token and PDP allow succeeds, scope update"""
        # Test setup
        mock_pdp_client.check_permission.return_value = True
        collection = _collection()
        await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        response = await pep_client.put(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            json=collection,
            headers=AUTH_HEADERS,
        )
        assert response.status_code == 200
        call_kwargs = mock_pdp_client.check_permission.call_args
        assert call_kwargs.kwargs.get("scope") == "update"

        # Test cleanup
        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_patch_collection_no_token_returns_401(
        self, pep_client, mock_pdp_client
    ):
        """PATCH /collections/{id} without token returns 401"""
        # Test setup
        collection = _collection()
        await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        response = await pep_client.patch(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            json={"description": "Updated"},
        )
        assert response.status_code == 401

        # Test cleanup
        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_patch_collection_authorized_succeeds(
        self, pep_client, mock_pdp_client
    ):
        """PATCH /collections/{id} with token succeeds, scope update"""
        # Test setup
        mock_pdp_client.check_permission.return_value = True
        collection = _collection()
        await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        response = await pep_client.patch(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            json={"description": "Updated"},
            headers=AUTH_HEADERS,
        )
        assert response.status_code == 200
        call_kwargs = mock_pdp_client.check_permission.call_args
        assert call_kwargs.kwargs.get("scope") == "update"

        # Test cleanup
        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )


def _allow_only_resource(mock_pdp_client, allowed_resource_id: str) -> None:
    """Allow PDP checks only for one Keycloak resource ID."""

    def _check_permission(*, access_token, resource_id, scope):
        if resource_id != allowed_resource_id:
            raise PermissionDeniedError(resource_id=resource_id, scope=scope)
        return True

    mock_pdp_client.check_permission.side_effect = _check_permission


class TestPEPCollectionStoredTenantAuthorization:
    """PUT/PATCH collection authorization uses the stored collection tenant."""

    @pytest.mark.asyncio
    async def test_patch_merge_without_tenant_succeeds_for_owning_tenant(
        self, pep_client, mock_pdp_client
    ):
        """Merge Patch without eic:tenant succeeds for the owning tenant."""
        _allow_only_resource(mock_pdp_client, "stac:collection:veda:*")
        collection = _collection(tenant="veda")
        create_response = await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        assert create_response.status_code == 201

        response = await pep_client.patch(
            f"{ROOT_PATH}/veda/collections/{collection['id']}",
            json={"description": "Updated by owning tenant"},
            headers=AUTH_HEADERS,
        )
        assert response.status_code == 200
        assert (
            mock_pdp_client.check_permission.call_args.kwargs.get("resource_id")
            == "stac:collection:veda:*"
        )

        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_patch_json_patch_without_tenant_succeeds_for_owning_tenant(
        self, pep_client, mock_pdp_client
    ):
        """JSON Patch without eic:tenant succeeds for the owning tenant."""
        _allow_only_resource(mock_pdp_client, "stac:collection:veda:*")
        collection = _collection(tenant="veda")
        create_response = await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        assert create_response.status_code == 201

        response = await pep_client.patch(
            f"{ROOT_PATH}/veda/collections/{collection['id']}",
            json=[
                {
                    "op": "replace",
                    "path": "/description",
                    "value": "Updated with JSON Patch",
                }
            ],
            headers={
                **AUTH_HEADERS,
                "Content-Type": "application/json-patch+json",
            },
        )
        assert response.status_code == 200
        assert (
            mock_pdp_client.check_permission.call_args.kwargs.get("resource_id")
            == "stac:collection:veda:*"
        )

        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_patch_json_patch_without_token_returns_401(
        self, pep_client, mock_pdp_client
    ):
        """Unauthenticated JSON Patch is rejected by PEP before any rewrite."""
        collection = _collection(tenant="veda")
        mock_pdp_client.check_permission.return_value = True
        create_response = await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        assert create_response.status_code == 201

        response = await pep_client.patch(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            json=[{"op": "replace", "path": "/description", "value": "Nope"}],
            headers={"Content-Type": "application/json-patch+json"},
        )
        assert response.status_code == 401

        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_patch_invalid_json_patch_returns_400(
        self, pep_client, mock_pdp_client
    ):
        """Invalid JSON Patch operations return 400 after authorization."""
        _allow_only_resource(mock_pdp_client, "stac:collection:veda:*")
        collection = _collection(tenant="veda")
        create_response = await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        assert create_response.status_code == 201

        response = await pep_client.patch(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            json=[{"op": "replace", "path": "/does-not-exist", "value": "x"}],
            headers={
                **AUTH_HEADERS,
                "Content-Type": "application/json-patch+json",
            },
        )
        assert response.status_code == 400
        assert "Invalid JSON Patch" in response.json()["detail"]
        assert (
            mock_pdp_client.check_permission.call_args.kwargs.get("resource_id")
            == "stac:collection:veda:*"
        )

        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_put_without_tenant_in_body_uses_stored_tenant(
        self, pep_client, mock_pdp_client
    ):
        """PUT without tenant in the body authorizes against stored tenant."""
        _allow_only_resource(mock_pdp_client, "stac:collection:veda:*")
        collection = _collection(tenant="veda")
        create_response = await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        assert create_response.status_code == 201

        put_body = dict(collection)
        put_body.pop("eic:tenant")
        put_body["description"] = "Replaced without tenant in body"
        response = await pep_client.put(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            json=put_body,
            headers=AUTH_HEADERS,
        )
        assert response.status_code == 200
        assert (
            mock_pdp_client.check_permission.call_args.kwargs.get("resource_id")
            == "stac:collection:veda:*"
        )

        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_stored_collection_without_tenant_falls_back_to_public(
        self, pep_client, mock_pdp_client
    ):
        """Collections without a tenant property authorize against public."""
        _allow_only_resource(mock_pdp_client, "stac:collection:public:*")
        collection = _collection()
        create_response = await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        assert create_response.status_code == 201

        response = await pep_client.patch(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            json={"description": "Updated public collection"},
            headers=AUTH_HEADERS,
        )
        assert response.status_code == 200
        assert (
            mock_pdp_client.check_permission.call_args.kwargs.get("resource_id")
            == "stac:collection:public:*"
        )

        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_patch_other_tenant_denied_even_with_own_tenant_in_body(
        self, pep_client, mock_pdp_client
    ):
        """A different tenant cannot PATCH by putting their tenant in the body."""
        collection = _collection(tenant="veda")
        mock_pdp_client.check_permission.return_value = True
        create_response = await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        assert create_response.status_code == 201

        _allow_only_resource(mock_pdp_client, "stac:collection:attacker:*")
        response = await pep_client.patch(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            json={
                "description": "Hijack attempt",
                "eic:tenant": "attacker",
            },
            headers=AUTH_HEADERS,
        )
        assert response.status_code == 403
        assert (
            mock_pdp_client.check_permission.call_args.kwargs.get("resource_id")
            == "stac:collection:veda:*"
        )

        mock_pdp_client.check_permission.side_effect = None
        mock_pdp_client.check_permission.return_value = True
        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_put_other_tenant_denied_even_with_own_tenant_in_body(
        self, pep_client, mock_pdp_client
    ):
        """A different tenant cannot PUT by putting their tenant in the body."""
        collection = _collection(tenant="veda")
        mock_pdp_client.check_permission.return_value = True
        create_response = await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        assert create_response.status_code == 201

        _allow_only_resource(mock_pdp_client, "stac:collection:attacker:*")
        put_body = dict(collection)
        put_body["eic:tenant"] = "attacker"
        put_body["description"] = "Hijack attempt"
        response = await pep_client.put(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}",
            json=put_body,
            headers=AUTH_HEADERS,
        )
        assert response.status_code == 403
        assert (
            mock_pdp_client.check_permission.call_args.kwargs.get("resource_id")
            == "stac:collection:veda:*"
        )

        mock_pdp_client.check_permission.side_effect = None
        mock_pdp_client.check_permission.return_value = True
        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_post_collection_still_uses_body_tenant(
        self, pep_client, mock_pdp_client
    ):
        """POST /collections still authorizes from the request body tenant."""
        mock_pdp_client.check_permission.return_value = True
        collection = _collection(tenant="veda")
        response = await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        assert response.status_code == 201
        assert (
            mock_pdp_client.check_permission.call_args.kwargs.get("resource_id")
            == "stac:collection:veda:*"
        )

        await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )

    @pytest.mark.asyncio
    async def test_delete_collection_not_intercepted_by_pep(
        self, pep_client, mock_pdp_client
    ):
        """DELETE /collections/{id} remains outside STAC PEP protected routes."""
        mock_pdp_client.check_permission.return_value = True
        collection = _collection(tenant="veda")
        create_response = await pep_client.post(
            COLLECTIONS_ENDPOINT, json=collection, headers=AUTH_HEADERS
        )
        assert create_response.status_code == 201
        mock_pdp_client.check_permission.reset_mock()

        response = await pep_client.delete(
            f"{COLLECTIONS_ENDPOINT}/{collection['id']}", headers=AUTH_HEADERS
        )
        assert response.status_code == 200
        mock_pdp_client.check_permission.assert_not_called()

    @pytest.mark.asyncio
    async def test_missing_collection_put_falls_back_to_public_then_404(
        self, pep_client, mock_pdp_client
    ):
        """PUT on a missing collection authorizes as public, then returns 404."""
        _allow_only_resource(mock_pdp_client, "stac:collection:public:*")
        missing = _collection()
        response = await pep_client.put(
            f"{COLLECTIONS_ENDPOINT}/{missing['id']}",
            json=missing,
            headers=AUTH_HEADERS,
        )
        assert (
            mock_pdp_client.check_permission.call_args.kwargs.get("resource_id")
            == "stac:collection:public:*"
        )
        assert response.status_code == 404
