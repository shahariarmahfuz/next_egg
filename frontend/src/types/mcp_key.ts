export interface McpPermissionMeta {
  code: string;
  name: string;
  module: string;
  module_label: string;
  category: "view" | "create" | "edit" | "delete";
  risk: "low" | "medium" | "high";
  description: string;
}

export interface McpKeyPreset {
  code: string;
  name: string;
  description: string;
  permissions: string[];
}

export interface McpKeyMetaResponse {
  endpoint_path: string;
  permissions: McpPermissionMeta[];
  presets: McpKeyPreset[];
  forbidden_permissions: string[];
}

export interface McpKeyItem {
  id: string;
  name: string;
  description?: string | null;
  key_prefix: string;
  permissions: string[];
  preset_code?: string | null;
  is_active: boolean;
  is_expired: boolean;
  expires_at?: string | null;
  last_used_at?: string | null;
  usage_count: number;
  service_user_id: string;
  service_user_name: string;
  created_by_id?: string | null;
  created_by_name?: string | null;
  revoked_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface McpKeyCreatePayload {
  name: string;
  description?: string | null;
  preset_code?: string | null;
  permissions?: string[];
  expires_at?: string | null;
}

export interface McpKeyUpdatePayload {
  name?: string;
  description?: string | null;
  preset_code?: string | null;
  permissions?: string[];
  is_active?: boolean;
  expires_at?: string | null;
  clear_expires_at?: boolean;
}

export interface McpKeyCreateResponse {
  key: McpKeyItem;
  raw_api_key: string;
}

export interface McpActivityItem {
  id: string;
  mcp_key_id?: string | null;
  mcp_key_name: string;
  action: string;
  tool_name: string;
  status: string;
  entity_type: string;
  entity_id?: string | null;
  ip_address?: string | null;
  summary?: string | null;
  payload?: Record<string, any> | null;
  created_at: string;
}
