from typing import Optional
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.dependencies.auth import get_current_user
from app.dependencies.db import get_db
from app.models.user import User
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    RecoveryResetPasswordRequest,
    RecoveryVerifyRequest,
    RecoveryVerifyResponse,
    RefreshTokenRequest,
    TokenResponse,
)
from app.schemas.common import ResponseModel
from app.schemas.user import UserResponse
from app.services.auth_service import auth_service

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login", response_model=ResponseModel[LoginResponse])
async def login(
    login_data: LoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """
    Authenticate user credentials, return Access Token in payload,
    and set HTTP-Only secure refresh token cookie.
    If account is in Recovery Mode, return recovery requirement details.
    """
    login_result, refresh_token = await auth_service.login(db, login_data)

    # Set HTTP-Only Cookie for Refresh Token if normal login
    if refresh_token:
        cookie_max_age = 30 * 86400 if login_data.remember_me else settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400
        response.set_cookie(
            key="refresh_token",
            value=refresh_token,
            httponly=True,
            secure=settings.is_production,
            samesite="lax",
            max_age=cookie_max_age,
        )

    return ResponseModel[LoginResponse](
        success=True,
        message=login_result.message or "Login successful",
        data=login_result,
    )


@router.post("/refresh", response_model=ResponseModel[TokenResponse])
async def refresh_token(
    request: Request,
    refresh_data: Optional[RefreshTokenRequest] = None,
    db: AsyncSession = Depends(get_db),
    response: Response = None,
):
    """Issue new access token from HTTP-only cookie or payload refresh token."""
    token_str = None
    if refresh_data and refresh_data.refresh_token:
        token_str = refresh_data.refresh_token
    elif request and request.cookies.get("refresh_token"):
        token_str = request.cookies.get("refresh_token")

    if not token_str:
        from app.exceptions.custom import UnauthorizedException
        raise UnauthorizedException("Refresh token is required")

    token_response = await auth_service.refresh_access_token(db, token_str)

    return ResponseModel[TokenResponse](
        success=True,
        message="Token refreshed successfully",
        data=token_response,
    )


@router.post("/logout", response_model=ResponseModel[dict])
async def logout(response: Response):
    """Clear refresh token HTTP-only cookie and logout user."""
    response.delete_cookie(key="refresh_token", httponly=True, samesite="lax")
    return ResponseModel[dict](
        success=True,
        message="Logged out successfully",
        data={},
    )


@router.get("/me", response_model=ResponseModel[dict])
async def get_me(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetch current authenticated user profile, active role, and permission list."""
    if getattr(current_user, "_mcp_api_key", None) is not None:
        permissions = sorted(list(getattr(current_user, "_mcp_permissions", set())))
    else:
        permissions = await auth_service.get_user_permissions(db, current_user)
    user_data = UserResponse.model_validate(current_user)

    return ResponseModel[dict](
        success=True,
        message="User profile retrieved",
        data={
            "user": user_data.model_dump(),
            "permissions": permissions,
        },
    )


@router.post("/recovery/verify", response_model=ResponseModel[RecoveryVerifyResponse])
async def verify_recovery_code(
    payload: RecoveryVerifyRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Verify Owner-authorized recovery code.
    If valid, issue a restricted, short-lived recovery session token.
    This session does NOT create a normal application session.
    """
    result = await auth_service.verify_recovery_code(db, payload.username, payload.recovery_code)
    return ResponseModel[RecoveryVerifyResponse](
        success=True,
        message=result.message,
        data=result,
    )


@router.post("/recovery/reset-password", response_model=ResponseModel[dict])
async def reset_password_with_recovery(
    payload: RecoveryResetPasswordRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Reset user password using restricted recovery session token.
    Hashes new password, automatically turns Recovery Mode OFF, and invalidates recovery session.
    """
    result = await auth_service.reset_password_with_recovery(
        db, payload.recovery_token, payload.new_password
    )
    return ResponseModel[dict](
        success=True,
        message=result["message"],
        data={},
    )

