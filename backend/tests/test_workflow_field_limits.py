import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


async def make_workflow(client: AsyncClient, headers: dict[str, str]) -> str:
    response = await client.post("/api/v1/workflows", json={"name": "Limits"}, headers=headers)
    assert response.status_code == 201
    return response.json()["id"]


async def test_create_accepts_name_of_200_and_description_of_5000(client, auth_headers):
    response = await client.post(
        "/api/v1/workflows",
        json={"name": "n" * 200, "description": "d" * 5000},
        headers=auth_headers,
    )
    assert response.status_code == 201


async def test_create_rejects_name_over_200_and_description_over_5000(client, auth_headers):
    long_name = await client.post(
        "/api/v1/workflows", json={"name": "n" * 201}, headers=auth_headers
    )
    long_description = await client.post(
        "/api/v1/workflows", json={"name": "ok", "description": "d" * 5001}, headers=auth_headers
    )
    assert long_name.status_code == 422
    assert long_description.status_code == 422


async def test_update_accepts_the_same_limits(client, auth_headers):
    workflow_id = await make_workflow(client, auth_headers)
    response = await client.put(
        f"/api/v1/workflows/{workflow_id}",
        json={"name": "n" * 200, "description": "d" * 5000},
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert len(response.json()["name"]) == 200


async def test_update_rejects_name_over_200(client, auth_headers):
    # Create already refused this, but update used to accept it (a 500 on PostgreSQL).
    workflow_id = await make_workflow(client, auth_headers)
    response = await client.put(
        f"/api/v1/workflows/{workflow_id}", json={"name": "n" * 201}, headers=auth_headers
    )
    assert response.status_code == 422
    stored = await client.get(f"/api/v1/workflows/{workflow_id}", headers=auth_headers)
    assert stored.json()["name"] == "Limits"


async def test_update_rejects_description_over_5000(client, auth_headers):
    workflow_id = await make_workflow(client, auth_headers)
    response = await client.put(
        f"/api/v1/workflows/{workflow_id}", json={"description": "d" * 5001}, headers=auth_headers
    )
    assert response.status_code == 422
