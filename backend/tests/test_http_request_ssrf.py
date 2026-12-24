import json
import socket

import httpx
import pytest

import app.services.engine.nodes.http_request as http_request_module
from app.services.engine.nodes.http_request import HttpRequestNode
from app.services.engine.nodes.url_safety import check_url_is_public

# Fake DNS so the tests never touch the network. Unknown hosts (IP literals) map to themselves.
FAKE_DNS = {
    "public.example": ["93.184.216.34"],
    "other.example": ["93.184.216.35"],
    "localhost": ["127.0.0.1"],
    "internal.example": ["10.0.0.5"],
    "mixed.example": ["93.184.216.34", "10.0.0.5"],
    "2130706433": ["127.0.0.1"],  # 127.0.0.1 written as one number
}


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        if host == "missing.example":
            raise socket.gaierror("no such host")
        ips = FAKE_DNS.get(host, [host])
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0)) for ip in ips]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://localhost/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "http://172.16.0.1/",
        "http://100.64.0.1/",
        "http://0.0.0.0/",
        "http://[::]/",
        "http://224.0.0.1/",
        "http://[ff02::1]/",
        "http://[64:ff9b::7f00:1]/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[fe80::1]/",
        "http://2130706433/",
        "http://internal.example/",
        "http://mixed.example/",
        "http://missing.example/",
        "file:///etc/passwd",
        "ftp://public.example/",
        "gopher://public.example/",
        "http:///no-host",
        "http://public.example:notaport/",
        "",
    ],
)
def test_blocked_urls_raise(url):
    with pytest.raises(ValueError):
        check_url_is_public(url)


@pytest.mark.parametrize(
    "url",
    ["http://public.example/", "https://public.example:8443/path?x=1", "http://93.184.216.34/"],
)
def test_public_urls_are_allowed(url):
    check_url_is_public(url)


def use_mock_server(monkeypatch, handler):
    """Make HttpRequestNode talk to `handler` instead of the network."""
    real_client = httpx.AsyncClient
    created: list[dict] = []

    def make_client(**kwargs):
        created.append(kwargs)
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(http_request_module.httpx, "AsyncClient", make_client)
    return created


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/admin",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
    ],
)
async def test_node_never_sends_a_request_to_an_internal_url(monkeypatch, url):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, text="secret")

    use_mock_server(monkeypatch, handler)

    with pytest.raises(ValueError):
        await HttpRequestNode().execute({}, {"url": url})
    assert seen == []


@pytest.mark.asyncio
async def test_node_blocks_a_redirect_to_an_internal_address(monkeypatch):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})

    use_mock_server(monkeypatch, handler)

    with pytest.raises(ValueError, match="internal"):
        await HttpRequestNode().execute({}, {"url": "http://public.example/start"})
    assert seen == ["http://public.example/start"]


@pytest.mark.asyncio
async def test_node_follows_a_safe_redirect(monkeypatch):
    def handler(request):
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "http://other.example/final"})
        return httpx.Response(200, json={"hello": "world"})

    use_mock_server(monkeypatch, handler)

    out = await HttpRequestNode().execute({}, {"url": "http://public.example/start"})
    assert out["status_code"] == 200
    assert out["ok"] is True
    assert out["data"] == {"hello": "world"}


@pytest.mark.asyncio
async def test_node_stops_after_too_many_redirects(monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(302, headers={"location": "http://public.example/again"})

    use_mock_server(monkeypatch, handler)

    with pytest.raises(ValueError, match="Too many redirects"):
        await HttpRequestNode().execute({}, {"url": "http://public.example/start"})
    assert len(calls) == http_request_module.MAX_REDIRECTS + 1


@pytest.mark.asyncio
async def test_node_rejects_a_response_that_is_too_large(monkeypatch):
    monkeypatch.setattr(http_request_module, "MAX_RESPONSE_BYTES", 100)
    use_mock_server(monkeypatch, lambda request: httpx.Response(200, content=b"x" * 101))

    with pytest.raises(ValueError, match="larger than"):
        await HttpRequestNode().execute({}, {"url": "http://public.example/big"})


@pytest.mark.asyncio
async def test_node_accepts_a_response_exactly_at_the_limit(monkeypatch):
    monkeypatch.setattr(http_request_module, "MAX_RESPONSE_BYTES", 100)
    use_mock_server(monkeypatch, lambda request: httpx.Response(200, content=b"x" * 100))

    out = await HttpRequestNode().execute({}, {"url": "http://public.example/ok"})
    assert out["text"] == "x" * 100


@pytest.mark.asyncio
async def test_node_caps_the_timeout(monkeypatch):
    created = use_mock_server(monkeypatch, lambda request: httpx.Response(200, text="ok"))

    await HttpRequestNode().execute({}, {"url": "http://public.example/", "timeout_seconds": 99999})
    assert created[0]["timeout"] == http_request_module.MAX_TIMEOUT_SECONDS


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_timeout", [0, -5])
async def test_node_rejects_a_non_positive_timeout(monkeypatch, bad_timeout):
    use_mock_server(monkeypatch, lambda request: httpx.Response(200, text="ok"))

    with pytest.raises(ValueError, match="timeout"):
        await HttpRequestNode().execute(
            {}, {"url": "http://public.example/", "timeout_seconds": bad_timeout}
        )


@pytest.mark.asyncio
async def test_authorization_header_is_dropped_on_a_cross_host_redirect(monkeypatch):
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers.get("authorization")))
        if request.url.host == "public.example":
            return httpx.Response(302, headers={"location": "http://other.example/next"})
        return httpx.Response(200, text="done")

    use_mock_server(monkeypatch, handler)

    await HttpRequestNode().execute(
        {}, {"url": "http://public.example/", "headers": {"Authorization": "Bearer abc"}}
    )
    assert seen == [("public.example", "Bearer abc"), ("other.example", None)]


@pytest.mark.asyncio
async def test_post_becomes_get_after_a_303_redirect(monkeypatch):
    seen = []

    def handler(request):
        seen.append((request.method, request.content))
        if len(seen) == 1:
            return httpx.Response(303, headers={"location": "http://public.example/result"})
        return httpx.Response(200, text="done")

    use_mock_server(monkeypatch, handler)

    await HttpRequestNode().execute(
        {}, {"url": "http://public.example/", "method": "POST", "body": {"a": 1}}
    )
    assert seen[0][0] == "POST"
    assert seen[0][1] != b""
    assert seen[1] == ("GET", b"")


@pytest.mark.asyncio
async def test_json_body_typed_in_the_editor_is_sent_as_written(monkeypatch):
    received = []

    def handler(request):
        received.append(request.content)
        return httpx.Response(200)

    use_mock_server(monkeypatch, handler)

    await HttpRequestNode().execute(
        {"name": "Ali"},
        {
            "url": "http://public.example/",
            "method": "POST",
            "body": '{"user": "{$.name}", "meta": {"tries": 1}}',
        },
    )

    assert json.loads(received[0]) == {"user": "Ali", "meta": {"tries": 1}}
