"""Ephemeral local browser session bootstrap."""

from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request

from sparkle.core.config import settings

router = APIRouter(prefix="/session", tags=["session"])


@router.get("", operation_id="getBrowserSession")
def get_browser_session(request: Request) -> dict[str, str]:
    origin = request.headers.get("origin")
    if origin is None:
        referer = request.headers.get("referer")
        if referer:
            parsed = urlsplit(referer)
            origin = f"{parsed.scheme}://{parsed.netloc}"
    if origin not in settings.allowed_origins:
        raise HTTPException(status_code=403, detail="trusted_origin_required")
    token = getattr(request.app.state, "browser_session_token", None)
    if not token:
        raise HTTPException(status_code=503, detail="session_unavailable")
    return {"token_type": "Bearer", "access_token": token}
