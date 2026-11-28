from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field


class McpPermissionMeta(BaseModel):
    code: str
    name: str
    module: str
    module_label: str
    category: str
    risk: str
    description: str


class McpToolModeMeta(BaseModel):
    code: str
    name: str
    description: str


class McpKeyPreset(BaseModel):
    code: str
    name: str
    description: str
    default_tool_mode: str = "full"
    permissions: List[str]


class McpCopyableUser(BaseModel):
    id: str
    full_name: str
    username: str
    role_name: str
    role_code: str
    assignable_permissions: List[str]
    excluded_forbidden_permissions: List[str]


class McpKeyMetaResponse(BaseModel):
    endpoint_path: str
    permissions: List[McpPermissionMeta]
    presets: List[McpKeyPreset]
    tool_modes: List[McpToolModeMeta] = Field(default_factory=list)
    forbidden_permissions: List[str]


class McpKeyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120, description="Human-readable label for this AI/Bot key")
    description: Optional[str] = Field(None, max_length=1000)
    preset_code: Optional[str] = Field(None, max_length=50)
    tool_mode: Optional[str] = Field(None, max_length=30, description="'full' or 'slm_compact'")
    copy_from_user_id: Optional[str] = Field(None, max_length=36, description="Copy safe assignable permissions from this active user")
    permissions: Optional[List[str]] = Field(None, description="Explicit permission codes; falls back to preset_code or copy_from_user_id if omitted")
    expires_at: Optional[datetime] = None


class McpKeyUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    description: Optional[str] = Field(None, max_length=1000)
    preset_code: Optional[str] = Field(None, max_length=50)
    tool_mode: Optional[str] = Field(None, max_length=30)
    copy_from_user_id: Optional[str] = Field(None, max_length=36)
    permissions: Optional[List[str]] = None
    is_active: Optional[bool] = None
    expires_at: Optional[datetime] = None
    clear_expires_at: bool = False


class McpKeyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: Optional[str] = None
    key_prefix: str
    permissions: List[str]
    preset_code: Optional[str] = None
    tool_mode: str = "full"
    copied_from_user_id: Optional[str] = None
    copied_from_user_name: Optional[str] = None
    is_active: bool
    is_expired: bool
    expires_at: Optional[datetime] = None
    last_used_at: Optional[datetime] = None
    usage_count: int
    service_user_id: str
    service_user_name: str
    created_by_id: Optional[str] = None
    created_by_name: Optional[str] = None
    revoked_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class McpKeyCreateResponse(BaseModel):
    key: McpKeyResponse
    raw_api_key: str


class McpActivityItem(BaseModel):
    id: str
    mcp_key_id: Optional[str] = None
    mcp_key_name: str
    action: str
    tool_name: str
    status: str
    entity_type: str
    entity_id: Optional[str] = None
    ip_address: Optional[str] = None
    summary: Optional[str] = None
    payload: Optional[Dict[str, Any]] = None
    created_at: datetime
