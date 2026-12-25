"""Security headers and request size limits for every request."""

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import store

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
    "media-src 'self' blob:; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
# Above any legal JSON body: 2,000,000 characters of transcript, fully escaped.
BODY_LIMIT = 32 * 1024 * 1024
# Room for the form fields and boundaries around an audio file of the maximum size.
FORM_OVERHEAD = 2 * 1024 * 1024
UPLOAD_PATH = "/api/ingest/audio"


class Guard:
    def __init__(self, app, authorize_upload):
        self.app = app
        self.authorize_upload = authorize_upload

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        headers = Headers(scope=scope)
        started = False

        async def secure_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                out = MutableHeaders(scope=message)
                out["Content-Security-Policy"] = CSP
                out["X-Content-Type-Options"] = "nosniff"
                out["Referrer-Policy"] = "no-referrer"
                out["X-Frame-Options"] = "DENY"
                if path == "/" or path.startswith(("/api/", "/auth/")):
                    out["Cache-Control"] = "no-store"
            await send(message)

        async def refuse(status, detail):
            await JSONResponse({"detail": detail}, status)(scope, receive, secure_send)

        upload = path == UPLOAD_PATH and scope["method"] == "POST"
        limit = store.upload_limit() + FORM_OVERHEAD if upload else BODY_LIMIT
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > limit:
            return await refuse(413, "Upload limit exceeded")
        if upload:
            # Form bodies are spooled to disk before the route runs, so check the caller first.
            try:
                await run_in_threadpool(self.authorize_upload, Request(scope))
            except HTTPException as e:
                return await refuse(e.status_code, e.detail)
            except Exception:
                await refuse(500, "Internal server error")
                raise
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:  # no, or a false, Content-Length
                raise HTTPException(413, "Upload limit exceeded")
            return message

        try:
            await self.app(scope, limited_receive, secure_send)
        except Exception:
            if not started:
                await refuse(500, "Internal server error")
            raise
