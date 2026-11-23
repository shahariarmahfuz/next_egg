from typing import List, Optional, Union
from fastapi import Depends
from app.dependencies.auth import get_current_user
from app.exceptions.custom import ForbiddenException
from app.models.user import User


class RequirePermission:
    """
    Permission Enforcement Middleware Dependency.
    Supports both normal RBAC users and scoped MCP/API keys.
    Example Usage:
        @router.post("/sales", dependencies=[Depends(RequirePermission("sales.create"))])
        @router.get("/reports", dependencies=[Depends(RequirePermission(["reports.view", "sales.view"]))])
    """

    def __init__(
        self,
        permissions: Union[str, List[str]],
        api_key_permissions: Optional[Union[str, List[str]]] = None,
    ):
        if isinstance(permissions, str):
            self.required_permissions = [permissions]
        else:
            self.required_permissions = permissions

        if api_key_permissions is None:
            self.api_key_required_permissions = None
        elif isinstance(api_key_permissions, str):
            self.api_key_required_permissions = [api_key_permissions]
        else:
            self.api_key_required_permissions = api_key_permissions

    async def __call__(self, current_user: User = Depends(get_current_user)) -> User:
        # Scoped MCP / API key path: enforce explicit per-key permission list, never bypass
        if getattr(current_user, "_mcp_api_key", None) is not None:
            effective_required = (
                self.api_key_required_permissions
                if self.api_key_required_permissions is not None
                else self.required_permissions
            )
            key_permissions = getattr(current_user, "_mcp_permissions", set())
            if not any(perm in key_permissions for perm in effective_required):
                raise ForbiddenException(
                    f"API key permission denied. Required permission: {', '.join(effective_required)}"
                )
            return current_user

        # Owner and Super Admin roles bypass all permission checks
        if current_user.role and current_user.role.code in ["owner", "super_admin"]:
            return current_user

        if not current_user.role or not current_user.role.permissions:
            raise ForbiddenException(
                f"Access denied. Missing required permission: {', '.join(self.required_permissions)}"
            )

        user_permission_codes = {p.code for p in current_user.role.permissions}

        # Check if user has at least one of the required permissions
        has_permission = any(perm in user_permission_codes for perm in self.required_permissions)

        if not has_permission:
            raise ForbiddenException(
                f"Permission denied. Required permission: {', '.join(self.required_permissions)}"
            )

        return current_user
