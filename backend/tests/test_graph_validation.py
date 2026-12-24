import uuid

import pytest

from app.core.security import create_access_token
from app.models.user import User
from app.models.workflow import Workflow, WorkflowStatus

NODE = {"id": "a", "type": "log"}
BAD_GRAPHS = [
    {"nodes": 5},
    {"edges": "x"},
    {"nodes": [1]},
    {"nodes": [{}]},
    {"nodes": [{"id": "", "type": "log"}]},
    {"nodes": [NODE, NODE]},
    {"nodes": [NODE], "edges": [{"id": "e", "source": "a", "target": "ghost"}]},
    {"nodes": [NODE], "edges": [{"id": "e", "source": "ghost", "target": "a"}]},
    {"nodes": [NODE], "edges": [{"id": "e", "source": "a", "target": "a"}] * 2},
]


async def make_user(db_session) -> tuple[User, dict]:
    user = User(email=f"{uuid.uuid4().hex}@example.com", full_name="U", hashed_password="unused")
    db_session.add(user)
    await db_session.commit()
    return user, {"Authorization": f"Bearer {create_access_token(subject=str(user.id))}"}


@pytest.mark.asyncio
@pytest.mark.parametrize("graph", BAD_GRAPHS)
async def test_invalid_graph_is_rejected_on_create_and_update(client, db_session, graph):
    _, headers = await make_user(db_session)

    created = await client.post(
        "/api/v1/workflows", headers=headers, json={"name": "bad", "graph": graph}
    )
    good = await client.post("/api/v1/workflows", headers=headers, json={"name": "good"})
    updated = await client.put(
        f"/api/v1/workflows/{good.json()['id']}", headers=headers, json={"graph": graph}
    )

    assert created.status_code == 422
    assert updated.status_code == 422


@pytest.mark.asyncio
async def test_a_bad_graph_saved_earlier_does_not_break_the_list_or_run(client, db_session):
    user, headers = await make_user(db_session)
    rows = [
        Workflow(user_id=user.id, name=name, graph=graph, status=WorkflowStatus.ACTIVE)
        for name, graph in (("number", {"nodes": 5}), ("twins", {"nodes": [NODE, NODE]}))
    ]
    db_session.add_all(rows)
    await db_session.commit()

    listed = await client.get("/api/v1/workflows", headers=headers)

    assert listed.status_code == 200
    assert {w["name"]: w["node_count"] for w in listed.json()["items"]} == {
        "number": 0,
        "twins": 2,
    }
    for row in rows:
        run = await client.post(f"/api/v1/workflows/{row.id}/execute", headers=headers, json={})
        assert run.status_code == 422
