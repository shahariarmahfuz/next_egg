import math
from typing import List, Optional
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.db import get_db
from app.dependencies.permissions import RequirePermission
from app.models.user import User
from app.schemas.common import PaginatedResponse, ResponseModel
from app.schemas.mcp_key import (
    McpActivityItem,
    McpCopyableUser,
    McpKeyCreate,
    McpKeyCreateResponse,
    McpKeyMetaResponse,
    McpKeyResponse,
    McpKeyUpdate,
)
from app.services.mcp_key_service import mcp_key_service

router = APIRouter(prefix="/mcp-keys", tags=["MCP & API Keys"])


@router.get("/meta", response_model=ResponseModel[McpKeyMetaResponse])
async def get_mcp_keys_meta(
    current_user: User = Depends(RequirePermission("mcp_key.manage")),
):
    """Return MCP endpoint path, assignable permission catalog, tool modes, and presets."""
    meta = mcp_key_service.get_meta(current_user)
    return ResponseModel[McpKeyMetaResponse](
        success=True,
        message="MCP key metadata retrieved successfully",
        data=meta,
    )


@router.get("/copyable-users", response_model=ResponseModel[List[McpCopyableUser]])
async def list_copyable_users(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("mcp_key.manage")),
):
    """List active non-service users whose safe permissions can be copied into an MCP API key."""
    users = await mcp_key_service.list_copyable_users(db, current_user)
    return ResponseModel[List[McpCopyableUser]](
        success=True,
        message="Copyable users retrieved successfully",
        data=users,
    )


@router.get("", response_model=ResponseModel[List[McpKeyResponse]])
async def list_mcp_keys(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("mcp_key.manage")),
):
    """List all scoped MCP & API keys."""
    keys = await mcp_key_service.list_keys(db)
    return ResponseModel[List[McpKeyResponse]](
        success=True,
        message="MCP API keys retrieved successfully",
        data=keys,
    )


@router.post("", response_model=ResponseModel[McpKeyCreateResponse], status_code=status.HTTP_201_CREATED)
async def create_mcp_key(
    data: McpKeyCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("mcp_key.manage")),
):
    """Create a new scoped MCP API key and its hidden non-login bot actor."""
    created = await mcp_key_service.create_key(db, current_user, data)
    return ResponseModel[McpKeyCreateResponse](
        success=True,
        message="MCP API key created successfully. Save the secret key now — it will not be shown again.",
        data=created,
    )


@router.get("/activity", response_model=ResponseModel[PaginatedResponse[McpActivityItem]])
async def list_mcp_activity(
    key_id: Optional[str] = Query(None, description="Filter by MCP Key ID"),
    tool_name: Optional[str] = Query(None, description="Search by tool/action or payload"),
    status_filter: Optional[str] = Query(None, description="Filter by status: success or error"),
    page: int = Query(1, ge=1),
    size: int = Query(30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("mcp_key.manage")),
):
    """List paginated MCP and API key audit activity logs."""
    items, total = await mcp_key_service.list_activity(
        db,
        key_id=key_id,
        tool_name=tool_name,
        status_filter=status_filter,
        page=page,
        size=size,
    )
    pages = math.ceil(total / size) if total > 0 else 0
    return ResponseModel[PaginatedResponse[McpActivityItem]](
        success=True,
        message="MCP activity logs retrieved successfully",
        data=PaginatedResponse[McpActivityItem](
            items=items,
            total=total,
            page=page,
            size=size,
            pages=pages,
        ),
    )


@router.put("/{key_id}", response_model=ResponseModel[McpKeyResponse])
async def update_mcp_key(
    key_id: str,
    data: McpKeyUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("mcp_key.manage")),
):
    """Update MCP key name, permissions, active state, or expiry."""
    updated = await mcp_key_service.update_key(db, current_user, key_id, data)
    return ResponseModel[McpKeyResponse](
        success=True,
        message="MCP API key updated successfully",
        data=updated,
    )


@router.post("/{key_id}/rotate", response_model=ResponseModel[McpKeyCreateResponse])
async def rotate_mcp_key(
    key_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("mcp_key.manage")),
):
    """Generate a new secret key for an existing active MCP key, invalidating the old secret immediately."""
    rotated = await mcp_key_service.rotate_key(db, current_user, key_id)
    return ResponseModel[McpKeyCreateResponse](
        success=True,
        message="MCP API key rotated successfully. Update your agent configuration with the new secret.",
        data=rotated,
    )


@router.delete("/{key_id}", response_model=ResponseModel[McpKeyResponse])
async def revoke_mcp_key(
    key_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RequirePermission("mcp_key.manage")),
):
    """Permanently revoke an MCP API key and deactivate its service actor."""
    revoked = await mcp_key_service.revoke_key(db, current_user, key_id)
    return ResponseModel[McpKeyResponse](
        success=True,
        message="MCP API key revoked permanently",
        data=revoked,
    )
