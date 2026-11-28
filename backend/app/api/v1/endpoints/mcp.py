import json
import uuid
from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import is_mcp_api_key
from app.dependencies.db import get_db
from app.exceptions.custom import UnauthorizedException
from app.mcp.protocol import process_mcp_payload
from app.mcp.tools import McpExecutionContext
from app.services.mcp_key_service import mcp_key_service

router = APIRouter(prefix="/mcp", tags=["MCP Server"])


def _extract_api_key(request: Request) -> str | None:
    x_api_key = request.headers.get("X-API-Key")
    if x_api_key:
        return x_api_key.strip()
    auth_header = request.headers.get("Authorization") or ""
    if auth_header.lower().startswith("bearer "):
        candidate = auth_header[7:].strip()
        if candidate:
            return candidate
    return None


def _wants_strict_sse(request: Request) -> bool:
    accept = (request.headers.get("Accept") or "").lower()
    return "text/event-stream" in accept and "application/json" not in accept and "*/*" not in accept


def _resolve_tool_mode(request: Request, api_key) -> str:
    raw = (
        request.query_params.get("profile")
        or request.query_params.get("mode")
        or request.headers.get("X-MCP-Profile")
        or ""
    ).strip().lower()
    if raw in ("slm", "slm_compact", "compact"):
        return "slm_compact"
    if raw in ("full", "enterprise"):
        return "full"
    return getattr(api_key, "tool_mode", None) or "full"


@router.post("")
@router.post("/", include_in_schema=False)
async def mcp_endpoint(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Remote Streamable HTTP MCP endpoint (`/api/v1/mcp`).
    Supports optional `?profile=slm` or `X-MCP-Profile: slm_compact` override on top of each key's configured `tool_mode`.
    Authenticates exclusively with scoped MCP API keys (`Authorization: Bearer egg_mcp_...` or `X-API-Key`).
    """
    raw_key = _extract_api_key(request)
    if not raw_key or not is_mcp_api_key(raw_key):
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32001,
                    "message": "Missing or invalid MCP API key. Pass 'Authorization: Bearer egg_mcp_...' or 'X-API-Key'.",
                },
            },
        )

    try:
        api_key, service_user, perms = await mcp_key_service.authenticate_key(db, raw_key)
    except UnauthorizedException as exc:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32001, "message": exc.message},
            },
        )

    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error: Invalid JSON body"},
            },
        )

    api_key_id = api_key.id
    api_key_name = api_key.name
    user_id = service_user.id
    actor_name = service_user.full_name
    effective_tool_mode = _resolve_tool_mode(request, api_key)
    # Persist last_used_at / usage_count updates from authenticate_key cleanly before tools run
    await db.commit()

    ip_addr = request.client.host if request.client else None
    ctx = McpExecutionContext(
        api_key=api_key,
        user=service_user,
        permissions=perms,
        api_key_id=api_key_id,
        api_key_name=api_key_name,
        user_id=user_id,
        actor_name=actor_name,
        ip_address=ip_addr,
        tool_mode=effective_tool_mode,
    )

    result = await process_mcp_payload(db, ctx, payload)
    if db.in_transaction():
        await db.commit()

    session_id = request.headers.get("Mcp-Session-Id") or str(uuid.uuid4())
    headers = {"Mcp-Session-Id": session_id}

    if result is None:
        return Response(status_code=status.HTTP_202_ACCEPTED, headers=headers)

    if _wants_strict_sse(request):
        sse_data = f"event: message\ndata: {json.dumps(result, ensure_ascii=False, default=str)}\n\n"
        return StreamingResponse(
            iter([sse_data]),
            media_type="text/event-stream",
            headers=headers,
        )

    return JSONResponse(content=result, headers=headers)


@router.get("")
@router.get("/", include_in_schema=False)
async def mcp_get_not_allowed():
    """Stateless Streamable HTTP MCP returns 405 for GET (no long-lived SSE stream)."""
    return JSONResponse(
        status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
        headers={"Allow": "POST, DELETE, OPTIONS"},
        content={"detail": "Use POST /api/v1/mcp for Streamable HTTP MCP JSON-RPC requests."},
    )


@router.delete("")
@router.delete("/", include_in_schema=False)
async def mcp_delete_session():
    """Terminate stateless MCP session cleanly."""
    return JSONResponse(status_code=status.HTTP_200_OK, content={"status": "session_closed"})
