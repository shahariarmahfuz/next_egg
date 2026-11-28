import json
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import (
    generate_mcp_api_key,
    get_password_hash,
    hash_mcp_api_key,
)
from app.exceptions.custom import (
    BadRequestException,
    ForbiddenException,
    NotFoundException,
    UnauthorizedException,
)
from app.mcp.permissions import (
    ALLOWED_MCP_PERMISSION_CODES,
    FORBIDDEN_MCP_PERMISSION_CODES,
    MCP_KEY_PRESETS,
    MCP_PERMISSION_CATALOG,
    MCP_PRESET_MAP,
    MCP_TOOL_MODES,
    VALID_MCP_TOOL_MODES,
    validate_mcp_permissions,
)
from app.models.activity_log import ActivityLog
from app.models.mcp_api_key import McpApiKey
from app.models.permission import Permission
from app.models.role import Role
from app.models.user import User
from app.repositories.role_repository import role_repository
from app.schemas.mcp_key import (
    McpActivityItem,
    McpCopyableUser,
    McpKeyCreate,
    McpKeyCreateResponse,
    McpKeyMetaResponse,
    McpKeyPreset,
    McpKeyResponse,
    McpKeyUpdate,
    McpPermissionMeta,
    McpToolModeMeta,
)
from app.services.role_service import OWNER_ONLY_PERMISSION_CODES


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_expired(expires_at: Optional[datetime]) -> bool:
    exp = _ensure_utc(expires_at)
    if exp is None:
        return False
    return exp <= datetime.now(timezone.utc)


def _is_owner(user: Optional[User]) -> bool:
    return bool(user and user.role and user.role.code == "owner")


def _parse_permissions(permissions_json: Optional[str]) -> List[str]:
    if not permissions_json:
        return []
    try:
        parsed = json.loads(permissions_json)
        if isinstance(parsed, list):
            return [str(x) for x in parsed]
    except Exception:
        pass
    return []


def _to_response(
    key: McpApiKey,
    copied_user_names: Optional[Dict[str, str]] = None,
) -> McpKeyResponse:
    copied_uid = getattr(key, "copied_from_user_id", None)
    copied_uname = (
        copied_user_names.get(copied_uid)
        if (copied_user_names and copied_uid)
        else None
    )
    return McpKeyResponse(
        id=key.id,
        name=key.name,
        description=key.description,
        key_prefix=key.key_prefix,
        permissions=_parse_permissions(key.permissions_json),
        preset_code=key.preset_code,
        tool_mode=getattr(key, "tool_mode", None) or "full",
        copied_from_user_id=copied_uid,
        copied_from_user_name=copied_uname,
        is_active=key.is_active,
        is_expired=_is_expired(key.expires_at),
        expires_at=key.expires_at,
        last_used_at=key.last_used_at,
        usage_count=key.usage_count or 0,
        service_user_id=key.service_user_id,
        service_user_name=key.service_user.full_name if key.service_user else f"MCP: {key.name}",
        created_by_id=key.created_by_id,
        created_by_name=key.created_by.full_name if key.created_by else None,
        revoked_at=key.revoked_at,
        created_at=key.created_at,
        updated_at=key.updated_at,
    )


class McpKeyService:
    def get_meta(self, current_user: User) -> McpKeyMetaResponse:
        is_owner = _is_owner(current_user)
        perms = [
            McpPermissionMeta(**p)
            for p in MCP_PERMISSION_CATALOG
            if is_owner or p["code"] not in OWNER_ONLY_PERMISSION_CODES
        ]
        presets = [McpKeyPreset(**p) for p in MCP_KEY_PRESETS]
        tool_modes = [McpToolModeMeta(**m) for m in MCP_TOOL_MODES]
        return McpKeyMetaResponse(
            endpoint_path="/api/v1/mcp",
            permissions=perms,
            presets=presets,
            tool_modes=tool_modes,
            forbidden_permissions=sorted(FORBIDDEN_MCP_PERMISSION_CODES),
        )

    def _resolve_tool_mode(
        self,
        requested_mode: Optional[str],
        preset_code: Optional[str],
        *,
        fallback: str = "full",
    ) -> str:
        if requested_mode is not None and requested_mode.strip():
            mode = requested_mode.strip()
            if mode not in VALID_MCP_TOOL_MODES:
                raise BadRequestException(
                    f"Unsupported tool_mode '{mode}'. Allowed values: {', '.join(sorted(VALID_MCP_TOOL_MODES))}."
                )
            return mode
        if preset_code and preset_code in MCP_PRESET_MAP:
            return str(MCP_PRESET_MAP[preset_code].get("default_tool_mode", fallback))
        return fallback

    def _extract_user_mcp_permissions(
        self,
        target_user: User,
        *,
        all_db_perm_codes: Set[str],
        is_caller_owner: bool,
    ) -> Tuple[List[str], List[str]]:
        if not target_user.role:
            return [], []
        if target_user.role.code in ("owner", "super_admin"):
            raw_codes = set(all_db_perm_codes) or (
                ALLOWED_MCP_PERMISSION_CODES | FORBIDDEN_MCP_PERMISSION_CODES
            )
        else:
            raw_codes = {p.code for p in (target_user.role.permissions or [])}

        assignable = sorted(
            c
            for c in raw_codes
            if c in ALLOWED_MCP_PERMISSION_CODES
            and (is_caller_owner or c not in OWNER_ONLY_PERMISSION_CODES)
        )
        excluded = sorted(
            c
            for c in raw_codes
            if c in FORBIDDEN_MCP_PERMISSION_CODES
            or (not is_caller_owner and c in OWNER_ONLY_PERMISSION_CODES)
        )
        return assignable, excluded

    async def list_copyable_users(
        self, db: AsyncSession, current_user: User
    ) -> List[McpCopyableUser]:
        is_caller_owner = _is_owner(current_user)
        all_perm_codes = set(
            (await db.execute(select(Permission.code))).scalars().all()
        )
        users_q = (
            select(User)
            .options(selectinload(User.role).selectinload(Role.permissions))
            .where(
                User.is_service_account == False,
                User.status == "active",
            )
            .order_by(User.full_name.asc())
        )
        users = (await db.execute(users_q)).scalars().all()

        result: List[McpCopyableUser] = []
        for u in users:
            assignable, excluded = self._extract_user_mcp_permissions(
                u,
                all_db_perm_codes=all_perm_codes,
                is_caller_owner=is_caller_owner,
            )
            result.append(
                McpCopyableUser(
                    id=u.id,
                    full_name=u.full_name,
                    username=u.username,
                    role_name=u.role.name if u.role else "No Role",
                    role_code=u.role.code if u.role else "",
                    assignable_permissions=assignable,
                    excluded_forbidden_permissions=excluded,
                )
            )
        return result

    async def _resolve_copy_user(
        self, db: AsyncSession, user_id: str, current_user: User
    ) -> Tuple[User, List[str]]:
        clean_uid = user_id.strip()
        target_user = (
            await db.execute(
                select(User)
                .options(selectinload(User.role).selectinload(Role.permissions))
                .where(
                    User.id == clean_uid,
                    User.is_service_account == False,
                )
            )
        ).scalar_one_or_none()
        if not target_user:
            raise NotFoundException(f"User '{clean_uid}' not found or cannot be copied.")
        if target_user.status != "active":
            raise BadRequestException(
                f"Cannot copy permissions from inactive user '{target_user.full_name}'."
            )

        all_perm_codes = set(
            (await db.execute(select(Permission.code))).scalars().all()
        )
        assignable, _ = self._extract_user_mcp_permissions(
            target_user,
            all_db_perm_codes=all_perm_codes,
            is_caller_owner=_is_owner(current_user),
        )
        return target_user, assignable

    def _resolve_requested_permissions(
        self,
        permissions: Optional[List[str]],
        preset_code: Optional[str],
        current_user: User,
    ) -> Tuple[List[str], Optional[str]]:
        resolved_preset = preset_code.strip() if preset_code else None
        raw_perms = permissions

        if resolved_preset:
            if resolved_preset not in MCP_PRESET_MAP and resolved_preset not in ("custom", "user_copy"):
                raise BadRequestException(f"Unknown preset_code '{resolved_preset}'.")
            if raw_perms is None and resolved_preset in MCP_PRESET_MAP:
                raw_perms = list(MCP_PRESET_MAP[resolved_preset]["permissions"])

        if raw_perms is None:
            raise BadRequestException("Provide either 'permissions' or a valid 'preset_code'.")

        validated = validate_mcp_permissions(raw_perms)

        if not _is_owner(current_user):
            owner_only_requested = [c for c in validated if c in OWNER_ONLY_PERMISSION_CODES]
            if owner_only_requested:
                raise ForbiddenException(
                    f"Only System Owner can assign restricted permissions to API keys: {', '.join(owner_only_requested)}"
                )

        if resolved_preset and resolved_preset in MCP_PRESET_MAP:
            preset_set = set(MCP_PRESET_MAP[resolved_preset]["permissions"])
            if set(validated) != preset_set:
                resolved_preset = "custom"

        return validated, resolved_preset

    async def _resolve_copied_user_names(
        self, db: AsyncSession, keys: List[McpApiKey]
    ) -> Dict[str, str]:
        ids = {
            k.copied_from_user_id
            for k in keys
            if getattr(k, "copied_from_user_id", None)
        }
        if not ids:
            return {}
        rows = (
            await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))
        ).all()
        return {uid: fname for uid, fname in rows}

    async def _get_service_role(self, db: AsyncSession) -> Role:
        role = await role_repository.get_by_code(db, "employee")
        if role:
            return role
        # Fallback to any non-owner role if employee role was customized
        res = await db.execute(select(Role).where(Role.code != "owner").order_by(Role.created_at.asc()))
        fallback = res.scalars().first()
        if not fallback:
            raise BadRequestException("No non-owner role available for service account binding.")
        return fallback

    async def list_keys(self, db: AsyncSession) -> List[McpKeyResponse]:
        query = (
            select(McpApiKey)
            .options(selectinload(McpApiKey.service_user), selectinload(McpApiKey.created_by))
            .order_by(McpApiKey.created_at.desc())
        )
        rows = list((await db.execute(query)).scalars().all())
        names_map = await self._resolve_copied_user_names(db, rows)
        return [_to_response(k, names_map) for k in rows]

    async def get_key(self, db: AsyncSession, key_id: str) -> McpApiKey:
        query = (
            select(McpApiKey)
            .options(
                selectinload(McpApiKey.service_user).selectinload(User.role),
                selectinload(McpApiKey.created_by),
            )
            .where(McpApiKey.id == key_id)
        )
        key = (await db.execute(query)).scalar_one_or_none()
        if not key:
            raise NotFoundException(f"MCP API Key '{key_id}' not found.")
        return key

    async def create_key(
        self, db: AsyncSession, current_user: User, data: McpKeyCreate
    ) -> McpKeyCreateResponse:
        clean_name = data.name.strip()
        if not clean_name:
            raise BadRequestException("Key name is required.")

        copied_user_id: Optional[str] = None
        if data.copy_from_user_id and data.copy_from_user_id.strip():
            target_user, assignable_perms = await self._resolve_copy_user(
                db, data.copy_from_user_id, current_user
            )
            copied_user_id = target_user.id
            if data.permissions is None:
                if not assignable_perms:
                    raise BadRequestException(
                        f"User '{target_user.full_name}' has no assignable MCP permissions."
                    )
                validated_perms = validate_mcp_permissions(assignable_perms)
                resolved_preset = (
                    data.preset_code.strip()
                    if (data.preset_code and data.preset_code.strip())
                    else "user_copy"
                )
                if resolved_preset not in ("custom", "user_copy") and resolved_preset not in MCP_PRESET_MAP:
                    raise BadRequestException(f"Unknown preset_code '{resolved_preset}'.")
            else:
                validated_perms, resolved_preset = self._resolve_requested_permissions(
                    data.permissions, data.preset_code or "user_copy", current_user
                )
        else:
            validated_perms, resolved_preset = self._resolve_requested_permissions(
                data.permissions, data.preset_code, current_user
            )

        tool_mode = self._resolve_tool_mode(data.tool_mode, resolved_preset, fallback="full")

        expires_at = _ensure_utc(data.expires_at)
        if expires_at is not None and expires_at <= datetime.now(timezone.utc):
            raise BadRequestException("Expiration timestamp must be in the future.")

        service_role = await self._get_service_role(db)

        service_user = User(
            full_name=f"MCP: {clean_name}"[:150],
            username=f"mcp_{uuid.uuid4().hex[:14]}",
            email=None,
            phone=None,
            password_hash=get_password_hash(secrets.token_urlsafe(32)),
            role_id=service_role.id,
            status="active",
            is_service_account=True,
        )
        db.add(service_user)
        await db.flush()

        raw_key, key_prefix, key_hash = generate_mcp_api_key()
        api_key = McpApiKey(
            name=clean_name,
            description=data.description.strip() if data.description and data.description.strip() else None,
            key_prefix=key_prefix,
            key_hash=key_hash,
            permissions_json=json.dumps(validated_perms),
            preset_code=resolved_preset,
            tool_mode=tool_mode,
            copied_from_user_id=copied_user_id,
            is_active=True,
            expires_at=expires_at,
            usage_count=0,
            service_user_id=service_user.id,
            created_by_id=current_user.id,
        )
        db.add(api_key)
        await db.flush()

        db.add(
            ActivityLog(
                user_id=current_user.id,
                action="mcp_key.create",
                entity_type="mcp_api_key",
                entity_id=api_key.id,
                payload=json.dumps({
                    "key_id": api_key.id,
                    "key_name": api_key.name,
                    "preset_code": resolved_preset,
                    "tool_mode": tool_mode,
                    "copied_from_user_id": copied_user_id,
                    "permissions_count": len(validated_perms),
                }),
            )
        )
        await db.commit()

        fresh = await self.get_key(db, api_key.id)
        names_map = await self._resolve_copied_user_names(db, [fresh])
        return McpKeyCreateResponse(key=_to_response(fresh, names_map), raw_api_key=raw_key)

    async def update_key(
        self, db: AsyncSession, current_user: User, key_id: str, data: McpKeyUpdate
    ) -> McpKeyResponse:
        key = await self.get_key(db, key_id)

        if key.revoked_at is not None and data.is_active is True:
            raise BadRequestException("Revoked API keys cannot be re-activated. Create a new key instead.")

        if data.name is not None:
            clean_name = data.name.strip()
            if not clean_name:
                raise BadRequestException("Key name cannot be empty.")
            key.name = clean_name
            if key.service_user:
                key.service_user.full_name = f"MCP: {clean_name}"[:150]
                db.add(key.service_user)

        if data.description is not None:
            key.description = data.description.strip() if data.description.strip() else None

        if data.copy_from_user_id is not None:
            if not data.copy_from_user_id.strip():
                key.copied_from_user_id = None
            else:
                target_user, assignable_perms = await self._resolve_copy_user(
                    db, data.copy_from_user_id, current_user
                )
                key.copied_from_user_id = target_user.id
                if data.permissions is None:
                    if not assignable_perms:
                        raise BadRequestException(
                            f"User '{target_user.full_name}' has no assignable MCP permissions."
                        )
                    key.permissions_json = json.dumps(validate_mcp_permissions(assignable_perms))
                    key.preset_code = data.preset_code.strip() if (data.preset_code and data.preset_code.strip()) else "user_copy"

        if data.permissions is not None or (
            data.preset_code is not None and not (data.copy_from_user_id and data.copy_from_user_id.strip())
        ):
            existing_perms = _parse_permissions(key.permissions_json)
            validated_perms, resolved_preset = self._resolve_requested_permissions(
                data.permissions if data.permissions is not None else existing_perms,
                data.preset_code,
                current_user,
            )
            key.permissions_json = json.dumps(validated_perms)
            key.preset_code = resolved_preset
            if resolved_preset in MCP_PRESET_MAP and data.copy_from_user_id is None:
                key.copied_from_user_id = None

        if data.tool_mode is not None:
            key.tool_mode = self._resolve_tool_mode(
                data.tool_mode, key.preset_code, fallback=key.tool_mode or "full"
            )

        if data.clear_expires_at:
            key.expires_at = None
        elif data.expires_at is not None:
            exp = _ensure_utc(data.expires_at)
            if exp and exp <= datetime.now(timezone.utc):
                raise BadRequestException("Expiration timestamp must be in the future.")
            key.expires_at = exp

        if data.is_active is not None:
            key.is_active = data.is_active
            if key.service_user:
                key.service_user.status = "active" if data.is_active else "inactive"
                db.add(key.service_user)

        db.add(key)
        db.add(
            ActivityLog(
                user_id=current_user.id,
                action="mcp_key.update",
                entity_type="mcp_api_key",
                entity_id=key.id,
                payload=json.dumps({
                    "key_id": key.id,
                    "key_name": key.name,
                    "is_active": key.is_active,
                    "tool_mode": key.tool_mode,
                    "copied_from_user_id": key.copied_from_user_id,
                    "permissions_count": len(_parse_permissions(key.permissions_json)),
                }),
            )
        )
        await db.commit()
        fresh = await self.get_key(db, key.id)
        names_map = await self._resolve_copied_user_names(db, [fresh])
        return _to_response(fresh, names_map)

    async def rotate_key(
        self, db: AsyncSession, current_user: User, key_id: str
    ) -> McpKeyCreateResponse:
        key = await self.get_key(db, key_id)
        if key.revoked_at is not None:
            raise BadRequestException("Cannot rotate a permanently revoked API key.")

        raw_key, key_prefix, key_hash = generate_mcp_api_key()
        key.key_prefix = key_prefix
        key.key_hash = key_hash
        db.add(key)
        db.add(
            ActivityLog(
                user_id=current_user.id,
                action="mcp_key.rotate",
                entity_type="mcp_api_key",
                entity_id=key.id,
                payload=json.dumps({
                    "key_id": key.id,
                    "key_name": key.name,
                    "new_prefix": key_prefix,
                }),
            )
        )
        await db.commit()
        fresh = await self.get_key(db, key.id)
        names_map = await self._resolve_copied_user_names(db, [fresh])
        return McpKeyCreateResponse(key=_to_response(fresh, names_map), raw_api_key=raw_key)

    async def revoke_key(
        self, db: AsyncSession, current_user: User, key_id: str
    ) -> McpKeyResponse:
        key = await self.get_key(db, key_id)
        if key.revoked_at is None:
            key.revoked_at = datetime.now(timezone.utc)
        key.is_active = False
        if key.service_user:
            key.service_user.status = "inactive"
            db.add(key.service_user)

        db.add(key)
        db.add(
            ActivityLog(
                user_id=current_user.id,
                action="mcp_key.revoke",
                entity_type="mcp_api_key",
                entity_id=key.id,
                payload=json.dumps({"key_id": key.id, "key_name": key.name}),
            )
        )
        await db.commit()
        fresh = await self.get_key(db, key.id)
        names_map = await self._resolve_copied_user_names(db, [fresh])
        return _to_response(fresh, names_map)

    async def authenticate_key(
        self, db: AsyncSession, raw_key: str
    ) -> Tuple[McpApiKey, User, Set[str]]:
        if not raw_key:
            raise UnauthorizedException("Missing API key")

        key_hash = hash_mcp_api_key(raw_key.strip())
        query = (
            select(McpApiKey)
            .options(selectinload(McpApiKey.service_user).selectinload(User.role))
            .where(McpApiKey.key_hash == key_hash)
        )
        api_key = (await db.execute(query)).scalar_one_or_none()
        if not api_key:
            raise UnauthorizedException("Invalid API key")

        if api_key.revoked_at is not None:
            raise UnauthorizedException("API key has been revoked")

        if not api_key.is_active:
            raise UnauthorizedException("API key is currently disabled")

        if _is_expired(api_key.expires_at):
            raise UnauthorizedException("API key has expired")

        service_user = api_key.service_user
        if not service_user or service_user.status != "active":
            raise UnauthorizedException("API key service actor is inactive")

        api_key.last_used_at = datetime.now(timezone.utc)
        api_key.usage_count = (api_key.usage_count or 0) + 1
        db.add(api_key)
        await db.flush()

        perms = set(_parse_permissions(api_key.permissions_json))
        return api_key, service_user, perms

    async def list_activity(
        self,
        db: AsyncSession,
        *,
        key_id: Optional[str] = None,
        tool_name: Optional[str] = None,
        status_filter: Optional[str] = None,
        page: int = 1,
        size: int = 30,
    ) -> Tuple[List[McpActivityItem], int]:
        base = (
            select(ActivityLog)
            .outerjoin(User, ActivityLog.user_id == User.id)
            .options(selectinload(ActivityLog.user))
            .where(
                or_(
                    ActivityLog.action.like("mcp.%"),
                    ActivityLog.action.like("mcp_key.%"),
                    User.is_service_account == True,
                )
            )
        )

        keys_res = await db.execute(select(McpApiKey))
        all_keys = keys_res.scalars().all()
        key_by_service_user = {k.service_user_id: k for k in all_keys}
        key_by_id = {k.id: k for k in all_keys}

        if key_id:
            target_key = key_by_id.get(key_id)
            if not target_key:
                return [], 0
            base = base.where(
                or_(
                    ActivityLog.user_id == target_key.service_user_id,
                    (ActivityLog.entity_type == "mcp_api_key")
                    & (ActivityLog.entity_id == target_key.id),
                    (ActivityLog.entity_type == "mcp_tool")
                    & (ActivityLog.entity_id == target_key.id),
                )
            )

        if tool_name and tool_name.strip():
            pat = f"%{tool_name.strip()}%"
            base = base.where(
                or_(
                    ActivityLog.action.ilike(pat),
                    ActivityLog.payload.ilike(pat),
                )
            )

        if status_filter and status_filter in ("success", "error"):
            base = base.where(ActivityLog.payload.ilike(f'%"status": "{status_filter}"%'))

        count_q = select(func.count()).select_from(base.subquery())
        total = (await db.execute(count_q)).scalar() or 0

        skip = (page - 1) * size
        rows = (
            await db.execute(
                base.order_by(ActivityLog.created_at.desc()).offset(skip).limit(size)
            )
        ).scalars().all()

        items: List[McpActivityItem] = []
        for row in rows:
            parsed_payload: Optional[Dict[str, Any]] = None
            if row.payload:
                try:
                    loaded = json.loads(row.payload)
                    if isinstance(loaded, dict):
                        parsed_payload = loaded
                except Exception:
                    parsed_payload = {"raw": row.payload}

            resolved_key = None
            if row.user_id and row.user_id in key_by_service_user:
                resolved_key = key_by_service_user[row.user_id]
            elif row.entity_id and row.entity_id in key_by_id:
                resolved_key = key_by_id[row.entity_id]
            elif parsed_payload and parsed_payload.get("key_id") in key_by_id:
                resolved_key = key_by_id[parsed_payload["key_id"]]

            key_name = (
                resolved_key.name
                if resolved_key
                else (
                    (parsed_payload.get("key_name") if parsed_payload else None)
                    or (row.user.full_name if row.user else "System")
                )
            )
            tool = (
                (parsed_payload.get("tool") if parsed_payload else None)
                or (row.action[4:] if row.action.startswith("mcp.") else row.action)
            )
            status_val = (
                (parsed_payload.get("status") if parsed_payload else None)
                or "success"
            )
            summary = parsed_payload.get("summary") if parsed_payload else None

            items.append(
                McpActivityItem(
                    id=row.id,
                    mcp_key_id=resolved_key.id if resolved_key else (parsed_payload.get("key_id") if parsed_payload else None),
                    mcp_key_name=key_name,
                    action=row.action,
                    tool_name=tool,
                    status=status_val,
                    entity_type=row.entity_type,
                    entity_id=row.entity_id,
                    ip_address=row.ip_address,
                    summary=summary,
                    payload=parsed_payload,
                    created_at=row.created_at,
                )
            )

        return items, total


mcp_key_service = McpKeyService()
