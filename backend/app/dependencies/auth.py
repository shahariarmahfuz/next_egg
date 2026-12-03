from typing import Optional
from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import decode_token, is_mcp_api_key
from app.dependencies.db import get_db
from app.exceptions.custom import ForbiddenException, UnauthorizedException
from app.models.user import User
from app.repositories.user_repository import user_repository
from app.services.mcp_key_service import mcp_key_service

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl=f"{settings.API_V1_STR}/auth/login", auto_error=False
)

API_KEY_BLOCKED_PATH_SEGMENTS = (
    "/hard-delete",
    "/mcp-keys",
    "/users",
    "/roles",
    "/permissions",
    "/settings",
    "/balance-adjustments",
    "/customer-balance-adjustments",
    "/supplier-balance-adjustments",
    "/adjust-balance",
    "/correct-stock",
    "/stock-adjustments",
    "/auth/recovery",
    "/calculators",
)


def _is_blocked_rest_route_for_api_key(request: Request) -> bool:
    path = request.url.path.rstrip("/")
    if path.endswith("/mcp"):
        return False
    if any(seg in path for seg in API_KEY_BLOCKED_PATH_SEGMENTS):
        return True
    if request.query_params.get("mode", "").lower() == "hard":
        return True
    if path.endswith("/profile") and request.method != "GET":
        return True
    return False


async def get_current_user(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    FastAPI Dependency resolving the authenticated user from:
    1. Scoped MCP/API Key (X-API-Key header or Bearer egg_mcp_...)
    2. JWT Bearer header or HTTP-only cookie
    """
    api_key_header = request.headers.get("X-API-Key")
    token_str = api_key_header or token or request.cookies.get("access_token")

    if not token_str:
        raise UnauthorizedException("Authentication token missing")

    if is_mcp_api_key(token_str):
        api_key, service_user, perms_set = await mcp_key_service.authenticate_key(db, token_str)
        if _is_blocked_rest_route_for_api_key(request):
            raise ForbiddenException("This endpoint cannot be accessed with an API key.")
        setattr(service_user, "_mcp_api_key", api_key)
        setattr(service_user, "_mcp_permissions", perms_set)
        request.state.mcp_api_key = api_key
        return service_user

    try:
        payload = decode_token(token_str)
        if payload.get("type") != "access":
            raise UnauthorizedException("Invalid token type")
        user_id: str = payload.get("sub")
        if not user_id:
            raise UnauthorizedException("Invalid token payload")
    except UnauthorizedException:
        raise
    except Exception:
        raise UnauthorizedException("Could not validate credentials")

    user = await user_repository.get_by_id_with_role(db, user_id)
    if not user or getattr(user, "is_service_account", False):
        raise UnauthorizedException("User not found")

    if user.status != "active":
        raise ForbiddenException(f"User account is {user.status}")

    return user


async def get_optional_current_user(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> Optional[User]:
    """
    Resolves authenticated user if valid token exists; returns None otherwise.
    """
    api_key_header = request.headers.get("X-API-Key")
    token_str = api_key_header or token or request.cookies.get("access_token")
    if not token_str or is_mcp_api_key(token_str):
        return None

    try:
        payload = decode_token(token_str)
        if payload.get("type") != "access":
            return None
        user_id: str = payload.get("sub")
        if not user_id:
            return None
        user = await user_repository.get_by_id_with_role(db, user_id)
        if not user or user.status != "active" or getattr(user, "is_service_account", False):
            return None
        return user
    except Exception:
        return None
