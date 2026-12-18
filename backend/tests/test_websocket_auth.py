import uuid
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import app.api.v1.endpoints.websocket as websocket_module
from app.core.security import create_access_token, create_refresh_token
from app.main import app
from app.models.user import UserRole


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _FakeSession:
    """Answers the two lookups the endpoint makes: the user, then the execution."""

    def __init__(self, answers):
        self.answers = iter(answers)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def execute(self, _statement):
        return _Result(next(self.answers))


@pytest.fixture
def known_user(monkeypatch: pytest.MonkeyPatch):
    """A user who owns the execution, so ONLY the token type can decide the result."""
    user = SimpleNamespace(id=uuid.uuid4(), role=UserRole.USER)
    execution = SimpleNamespace(id=uuid.uuid4())
    monkeypatch.setattr(
        websocket_module, "async_session_factory", lambda: _FakeSession([user, execution])
    )
    return user, execution


def test_websocket_accepts_access_token(known_user):
    user, execution = known_user
    token = create_access_token(subject=str(user.id))
    with TestClient(app) as ws_client:
        with ws_client.websocket_connect(
            f"/api/v1/ws/executions/{execution.id}?token={token}"
        ) as ws:
            ws.send_text("ping")
            assert ws.receive_text() == "pong"


def test_websocket_rejects_refresh_token(known_user):
    user, execution = known_user
    token = create_refresh_token(subject=str(user.id))
    with TestClient(app) as ws_client:
        with pytest.raises(WebSocketDisconnect):
            with ws_client.websocket_connect(f"/api/v1/ws/executions/{execution.id}?token={token}"):
                pass


def test_websocket_rejects_missing_token(known_user):
    _, execution = known_user
    with TestClient(app) as ws_client:
        with pytest.raises(WebSocketDisconnect):
            with ws_client.websocket_connect(f"/api/v1/ws/executions/{execution.id}"):
                pass


def test_websocket_rejects_garbage_token(known_user):
    _, execution = known_user
    with TestClient(app) as ws_client:
        with pytest.raises(WebSocketDisconnect):
            with ws_client.websocket_connect(
                f"/api/v1/ws/executions/{execution.id}?token=not-a-jwt"
            ):
                pass
