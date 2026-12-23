import json

from app.core.config import settings


class BodySizeLimitMiddleware:
    """Answer 413 to any request whose body is bigger than MAX_REQUEST_BODY_BYTES.

    The limit is checked twice: against the Content-Length header (so a huge upload is refused
    before it is read) and against the bytes actually received (so a client that sends no
    Content-Length, or lies about it, is stopped too).
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = settings.MAX_REQUEST_BODY_BYTES
        for name, value in scope["headers"]:
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = 0
                if declared > limit:
                    await self._reject(send, limit)
                    return

        received = 0
        too_large = False
        rejected = False

        async def limited_receive():
            nonlocal received, too_large
            if too_large:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # Stop feeding the app. FastAPI turns a failed body read into its own 400
                    # answer, so tracking_send below replaces whatever it sends with the 413.
                    too_large = True
                    return {"type": "http.disconnect"}
            return message

        async def tracking_send(message):
            nonlocal rejected
            if too_large:
                if not rejected:
                    rejected = True
                    await self._reject(send, limit)
                return
            await send(message)

        await self.app(scope, limited_receive, tracking_send)
        if too_large and not rejected:
            await self._reject(send, limit)

    @staticmethod
    async def _reject(send, limit: int) -> None:
        body = json.dumps({"detail": f"Request body too large (limit {limit} bytes)"}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"connection", b"close"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
