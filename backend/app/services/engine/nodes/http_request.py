import asyncio
import json
from typing import Any

import httpx

from app.services.engine.nodes.base import BaseNode, interpolate_template
from app.services.engine.nodes.url_safety import check_url_is_public

MAX_REDIRECTS = 5
MAX_RESPONSE_BYTES = 1_000_000
MAX_TIMEOUT_SECONDS = 30.0
REDIRECT_STATUSES_TO_GET = (301, 302, 303)


class HttpRequestNode(BaseNode):
    node_type = "http_request"

    async def execute(
        self,
        input_data: dict[str, Any],
        config: dict[str, Any],
    ) -> dict[str, Any]:
        url_template = config.get("url", "")
        url = interpolate_template(url_template, input_data)
        if not url:
            raise ValueError("URL is required for HTTP Request node")

        method = config.get("method", "GET").upper()
        raw_headers = config.get("headers", {}) or {}
        headers = {k: interpolate_template(str(v), input_data) for k, v in raw_headers.items()}

        raw_body = config.get("body")
        data = None
        json_body = None

        if raw_body is not None:
            if isinstance(raw_body, str):
                interpolated_body = interpolate_template(raw_body, input_data)
                try:
                    json_body = json.loads(interpolated_body)
                except Exception:
                    data = interpolated_body
            elif isinstance(raw_body, (dict, list)):
                json_body = raw_body

        timeout_seconds = float(config.get("timeout_seconds", 30))
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than 0")
        timeout_seconds = min(timeout_seconds, MAX_TIMEOUT_SECONDS)

        # Redirects are followed by hand so that EVERY hop is checked, not only the first URL.
        async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
            current_url = url
            for _ in range(MAX_REDIRECTS + 1):
                # getaddrinfo blocks, so run it in a thread to keep the event loop free.
                await asyncio.to_thread(check_url_is_public, current_url)

                async with client.stream(
                    method=method,
                    url=current_url,
                    headers=headers,
                    json=json_body,
                    content=data,
                ) as response:
                    if response.is_redirect:
                        next_url = httpx.URL(current_url).join(response.headers["location"])
                        if _origin(next_url) != _origin(httpx.URL(current_url)):
                            headers = {
                                k: v
                                for k, v in headers.items()
                                if k.lower() not in ("authorization", "cookie")
                            }
                        if response.status_code in REDIRECT_STATUSES_TO_GET and method != "GET":
                            method = "GET"
                            json_body = None
                            data = None
                        current_url = str(next_url)
                        continue

                    content = await _read_limited(response)
                    text = content.decode(response.encoding or "utf-8", errors="replace")
                    try:
                        response_json = json.loads(text)
                    except Exception:
                        response_json = None

                    return {
                        "status_code": response.status_code,
                        "headers": dict(response.headers),
                        "data": response_json if response_json is not None else text,
                        "text": text,
                        "ok": response.is_success,
                    }

        raise ValueError(f"Too many redirects (more than {MAX_REDIRECTS})")


def _origin(url: httpx.URL) -> tuple[str, str, int | None]:
    return (url.scheme, url.host, url.port)


async def _read_limited(response: httpx.Response) -> bytes:
    """Read the response body, stopping as soon as it is larger than MAX_RESPONSE_BYTES."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > MAX_RESPONSE_BYTES:
            raise ValueError(f"Response body is larger than {MAX_RESPONSE_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)
