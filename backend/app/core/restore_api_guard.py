"""Keep data API requests away from the database and files during full restore."""

from contextlib import asynccontextmanager

from fastapi import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from backend.app.core.config import settings

_active_requests = 0
_restoring = False


@asynccontextmanager
async def pause_api_requests():
    global _restoring
    if _active_requests:
        raise HTTPException(409, "API requests are in progress. Retry the restore after they finish")
    _restoring = True
    try:
        yield
    finally:
        _restoring = False


class RestoreApiGuard:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        global _active_requests
        if scope["type"] != "http" or scope["method"] == "OPTIONS":
            await self.app(scope, receive, send)
            return

        prefix = settings.api_prefix.rstrip("/")
        path = scope["path"].rstrip("/")
        root = scope.get("root_path", "").rstrip("/")
        if root and path.startswith(root + "/"):
            path = path[len(root) :]
        local_restore = path.startswith(f"{prefix}/local-backup/backups/") and path.endswith("/restore")
        if not path.startswith(prefix + "/") or path == f"{prefix}/settings/restore" or local_restore:
            await self.app(scope, receive, send)
            return
        if _restoring:
            await JSONResponse({"detail": "A full restore is in progress"}, status_code=409)(scope, receive, send)
            return

        _active_requests += 1
        try:
            await self.app(scope, receive, send)
        finally:
            _active_requests -= 1
