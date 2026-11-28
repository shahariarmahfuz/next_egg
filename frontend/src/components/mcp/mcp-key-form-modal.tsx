"use client";

import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  AlertTriangle,
  Bot,
  CheckSquare,
  Copy,
  Loader2,
  Lock,
  Search,
  ShieldCheck,
  Sparkles,
  Square,
  Users,
  X,
} from "lucide-react";
import { mcpKeyService } from "@/services/api";
import {
  McpCopyableUser,
  McpKeyCreateResponse,
  McpKeyItem,
  McpKeyMetaResponse,
  McpKeyUpdatePayload,
  McpPermissionMeta,
  McpToolMode,
  McpToolModeMeta,
} from "@/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

interface McpKeyFormModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  meta?: McpKeyMetaResponse;
  editingKey: McpKeyItem | null;
  onCreated: (created: McpKeyCreateResponse) => void;
  onUpdated: () => void;
}

const CATEGORY_BADGE_CLASS: Record<string, string> = {
  view: "bg-sky-500/10 text-sky-600 dark:text-sky-400 border-sky-500/20",
  create: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/20",
  edit: "bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/20",
  delete: "bg-rose-500/10 text-rose-600 dark:text-rose-400 border-rose-500/20",
};

const FALLBACK_TOOL_MODES: McpToolModeMeta[] = [
  {
    code: "slm_compact",
    name: "Compact AI / Small Model Mode (SLM)",
    description:
      "Exposes focused daily business tools (~16 tools) with compact schemas and concise JSON responses for custom/local 4B AI models.",
  },
  {
    code: "full",
    name: "Full Enterprise MCP Mode",
    description:
      "Exposes all permitted tools (up to 77 tools) including bulk reconciliation, purchases, suppliers, returns, and farm operations.",
  },
];

function computeExpiryIso(option: string): string | null {
  if (!option || option === "never" || option === "keep") return null;
  const daysMap: Record<string, number> = {
    "30d": 30,
    "90d": 90,
    "365d": 365,
  };
  const days = daysMap[option];
  if (!days) return null;
  return new Date(Date.now() + days * 24 * 60 * 60 * 1000).toISOString();
}

export function McpKeyFormModal({
  open,
  onOpenChange,
  meta,
  editingKey,
  onCreated,
  onUpdated,
}: McpKeyFormModalProps) {
  const isEdit = Boolean(editingKey);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [expiryChoice, setExpiryChoice] = useState("never");
  const [toolMode, setToolMode] = useState<McpToolMode>("full");
  const [selectedPerms, setSelectedPerms] = useState<string[]>([]);
  const [presetCode, setPresetCode] = useState<string | null>("daily_entry_add_only");
  const [selectedCopyUserId, setSelectedCopyUserId] = useState("");
  const [copiedFromUserId, setCopiedFromUserId] = useState<string | null>(null);
  const [copiedUserInfo, setCopiedUserInfo] = useState<McpCopyableUser | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const { data: copyableUsersRes, isLoading: isLoadingUsers } = useQuery({
    queryKey: ["mcp-copyable-users"],
    queryFn: () => mcpKeyService.getCopyableUsers(),
    enabled: open,
  });
  const copyableUsers = useMemo(
    () => copyableUsersRes?.data || [],
    [copyableUsersRes]
  );

  useEffect(() => {
    if (!open) return;
    setFormError(null);
    setSearchQuery("");
    setCopiedUserInfo(null);

    if (editingKey) {
      setName(editingKey.name);
      setDescription(editingKey.description || "");
      setSelectedPerms(editingKey.permissions || []);
      setPresetCode(editingKey.preset_code || "custom");
      setToolMode(editingKey.tool_mode || "full");
      setCopiedFromUserId(editingKey.copied_from_user_id || null);
      setSelectedCopyUserId(editingKey.copied_from_user_id || "");
      setExpiryChoice(editingKey.expires_at ? "keep" : "never");
    } else {
      setName("");
      setDescription("");
      setExpiryChoice("never");
      setCopiedFromUserId(null);
      setSelectedCopyUserId("");
      const defaultPreset =
        meta?.presets.find((p) => p.code === "daily_entry_add_only") || meta?.presets[0];
      if (defaultPreset) {
        setSelectedPerms(defaultPreset.permissions);
        setPresetCode(defaultPreset.code);
        setToolMode(defaultPreset.default_tool_mode || "full");
      } else {
        setSelectedPerms([]);
        setPresetCode(null);
        setToolMode("full");
      }
    }
  }, [open, editingKey, meta]);

  const selectedSet = useMemo(() => new Set(selectedPerms), [selectedPerms]);

  const permByCode = useMemo(() => {
    const map = new Map<string, McpPermissionMeta>();
    for (const p of meta?.permissions || []) {
      map.set(p.code, p);
    }
    return map;
  }, [meta]);

  const groupedModules = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const groups = new Map<
      string,
      { module: string; label: string; perms: McpPermissionMeta[] }
    >();

    for (const p of meta?.permissions || []) {
      if (
        q &&
        !p.name.toLowerCase().includes(q) &&
        !p.code.toLowerCase().includes(q) &&
        !p.module_label.toLowerCase().includes(q)
      ) {
        continue;
      }
      if (!groups.has(p.module)) {
        groups.set(p.module, { module: p.module, label: p.module_label, perms: [] });
      }
      groups.get(p.module)!.perms.push(p);
    }

    return Array.from(groups.values());
  }, [meta, searchQuery]);

  const hasEditOrDelete = useMemo(() => {
    return selectedPerms.some((code) => {
      const p = permByCode.get(code);
      return p && (p.category === "edit" || p.category === "delete");
    });
  }, [selectedPerms, permByCode]);

  const toolModesList = useMemo(
    () => (meta?.tool_modes && meta.tool_modes.length > 0 ? meta.tool_modes : FALLBACK_TOOL_MODES),
    [meta]
  );

  const syncPresetMatch = (nextPerms: string[], keepCopiedUser = false) => {
    const nextSet = new Set(nextPerms);
    const match = meta?.presets.find(
      (preset) =>
        preset.permissions.length === nextSet.size &&
        preset.permissions.every((c) => nextSet.has(c))
    );
    if (match) {
      setPresetCode(match.code);
      if (!keepCopiedUser) {
        setCopiedFromUserId(null);
        setCopiedUserInfo(null);
      }
    } else {
      setPresetCode(keepCopiedUser && copiedFromUserId ? "user_copy" : "custom");
    }
  };

  const applyPreset = (code: string) => {
    const found = meta?.presets.find((p) => p.code === code);
    if (!found) return;
    setSelectedPerms([...found.permissions]);
    setPresetCode(found.code);
    if (found.default_tool_mode) {
      setToolMode(found.default_tool_mode);
    }
    setCopiedFromUserId(null);
    setCopiedUserInfo(null);
    setFormError(null);
  };

  const applyCopyFromUser = () => {
    const found = copyableUsers.find((u) => u.id === selectedCopyUserId);
    if (!found) {
      setFormError("Please select an active user to copy permissions from.");
      return;
    }
    if (found.assignable_permissions.length === 0) {
      setFormError(`User "${found.full_name}" has no assignable MCP permissions.`);
      return;
    }
    setSelectedPerms([...found.assignable_permissions]);
    setPresetCode("user_copy");
    setCopiedFromUserId(found.id);
    setCopiedUserInfo(found);
    setFormError(null);
    toast.success(`Copied ${found.assignable_permissions.length} permissions from ${found.full_name}`);
  };

  const togglePermission = (code: string) => {
    setFormError(null);
    const next = selectedSet.has(code)
      ? selectedPerms.filter((c) => c !== code)
      : [...selectedPerms, code];
    setSelectedPerms(next);
    syncPresetMatch(next, Boolean(copiedFromUserId));
  };

  const setModuleQuick = (perms: McpPermissionMeta[], mode: "view_create" | "all" | "clear") => {
    setFormError(null);
    const modCodes = new Set(perms.map((p) => p.code));
    const others = selectedPerms.filter((c) => !modCodes.has(c));
    let additions: string[] = [];
    if (mode === "all") {
      additions = perms.map((p) => p.code);
    } else if (mode === "view_create") {
      additions = perms
        .filter((p) => p.category === "view" || p.category === "create")
        .map((p) => p.code);
    }
    const next = [...others, ...additions];
    setSelectedPerms(next);
    syncPresetMatch(next, Boolean(copiedFromUserId));
  };

  const createMutation = useMutation({
    mutationFn: () =>
      mcpKeyService.createKey({
        name: name.trim(),
        description: description.trim() || null,
        preset_code: presetCode,
        tool_mode: toolMode,
        copy_from_user_id: copiedFromUserId || null,
        permissions: selectedPerms,
        expires_at: computeExpiryIso(expiryChoice),
      }),
    onSuccess: (res) => {
      if (res.success && res.data) {
        toast.success("MCP API key created");
        onOpenChange(false);
        onCreated(res.data);
      }
    },
    onError: (err: any) => {
      setFormError(err?.message || "Failed to create MCP API key.");
    },
  });

  const updateMutation = useMutation({
    mutationFn: () => {
      if (!editingKey) throw new Error("No key selected");
      const payload: McpKeyUpdatePayload = {
        name: name.trim(),
        description: description.trim() || null,
        preset_code: presetCode,
        tool_mode: toolMode,
        copy_from_user_id: copiedFromUserId !== null ? copiedFromUserId : editingKey.copied_from_user_id ? "" : null,
        permissions: selectedPerms,
      };
      if (expiryChoice === "never") {
        payload.clear_expires_at = true;
      } else if (expiryChoice !== "keep") {
        payload.expires_at = computeExpiryIso(expiryChoice);
      }
      return mcpKeyService.updateKey(editingKey.id, payload);
    },
    onSuccess: (res) => {
      if (res.success) {
        toast.success("MCP API key updated");
        onOpenChange(false);
        onUpdated();
      }
    },
    onError: (err: any) => {
      setFormError(err?.message || "Failed to update MCP API key.");
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      setFormError("Please enter a name for this key (e.g. Daily Egg AI Assistant).");
      return;
    }
    if (selectedPerms.length === 0) {
      setFormError("Select at least one permission for this API key.");
      return;
    }
    setFormError(null);
    if (isEdit) {
      updateMutation.mutate();
    } else {
      createMutation.mutate();
    }
  };

  const isPending = createMutation.isPending || updateMutation.isPending;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl max-h-[92vh] overflow-hidden flex flex-col p-0 gap-0 rounded-2xl">
        <DialogHeader className="px-6 pt-6 pb-4 border-b border-border/60">
          <DialogTitle className="flex items-center gap-2 text-lg">
            <ShieldCheck className="h-5 w-5 text-violet-500" />
            {isEdit ? `Configure AI Key: ${editingKey?.name}` : "Create Scoped AI / MCP Key"}
          </DialogTitle>
          <DialogDescription>
            This key creates a hidden AI service actor (<code className="text-xs font-mono">MCP: {name.trim() || "Key Name"}</code>) and only exposes permitted tools to AI models.
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="flex-1 overflow-y-auto px-6 py-5 space-y-5">
          {formError && (
            <div className="rounded-xl border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm text-destructive">
              {formError}
            </div>
          )}

          {/* Basic Metadata */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <Label htmlFor="mcp-key-name">Key Name *</Label>
              <Input
                id="mcp-key-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Daily Egg AI Assistant"
                maxLength={120}
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="mcp-key-expiry">Expiration</Label>
              <select
                id="mcp-key-expiry"
                value={expiryChoice}
                onChange={(e) => setExpiryChoice(e.target.value)}
                className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm ring-offset-background focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2"
              >
                {isEdit && editingKey?.expires_at && (
                  <option value="keep">
                    Keep current ({new Date(editingKey.expires_at).toLocaleDateString()})
                  </option>
                )}
                <option value="never">Never expires</option>
                <option value="30d">30 days from now</option>
                <option value="90d">90 days from now</option>
                <option value="365d">1 year from now</option>
              </select>
            </div>
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="mcp-key-desc">Description (optional)</Label>
            <Textarea
              id="mcp-key-desc"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Which AI model or operator workflow uses this key?"
              rows={2}
              maxLength={500}
            />
          </div>

          {/* AI Agent Tool Mode */}
          <div className="space-y-2">
            <Label className="flex items-center gap-1.5">
              <Bot className="h-3.5 w-3.5 text-violet-500" />
              AI Agent Tool Mode
            </Label>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              {toolModesList.map((m) => {
                const active = toolMode === m.code;
                return (
                  <button
                    key={m.code}
                    type="button"
                    onClick={() => setToolMode(m.code)}
                    className={`text-left rounded-xl border p-3 transition-all ${
                      active
                        ? "border-violet-500 bg-violet-500/10 ring-1 ring-violet-500/30"
                        : "border-border/60 hover:border-violet-500/40 bg-card/60"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-foreground">{m.name}</span>
                      <Badge
                        variant="outline"
                        className={`text-[10px] px-1.5 py-0 ${
                          m.code === "slm_compact"
                            ? "border-emerald-500/40 text-emerald-600 dark:text-emerald-400"
                            : ""
                        }`}
                      >
                        {m.code === "slm_compact" ? "SLM" : "FULL"}
                      </Badge>
                    </div>
                    <p className="text-[11px] text-muted-foreground mt-1 leading-relaxed">
                      {m.description}
                    </p>
                  </button>
                );
              })}
            </div>
          </div>

          {/* 1-Click Presets */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <Label className="flex items-center gap-1.5">
                <Sparkles className="h-3.5 w-3.5 text-violet-500" />
                Quick Permission Presets
              </Label>
              <span className="text-xs text-muted-foreground">
                {selectedPerms.length} permission{selectedPerms.length === 1 ? "" : "s"} selected
              </span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              {(meta?.presets || []).map((preset) => {
                const active = presetCode === preset.code;
                return (
                  <button
                    key={preset.code}
                    type="button"
                    onClick={() => applyPreset(preset.code)}
                    className={`text-left rounded-xl border p-3 transition-all ${
                      active
                        ? "border-violet-500 bg-violet-500/10 ring-1 ring-violet-500/30"
                        : "border-border/60 hover:border-violet-500/40 bg-card/60"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-foreground">{preset.name}</span>
                      <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                        {preset.permissions.length}
                      </Badge>
                    </div>
                    <p className="text-[11px] text-muted-foreground mt-1 line-clamp-2">
                      {preset.description}
                    </p>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Copy Permissions From Existing User */}
          <div className="rounded-xl border border-border/70 bg-card/60 p-3.5 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <Label className="flex items-center gap-1.5 text-xs font-semibold">
                <Users className="h-3.5 w-3.5 text-sky-500" />
                Or Copy Permissions from an Existing User
              </Label>
              {copiedFromUserId && (
                <button
                  type="button"
                  onClick={() => {
                    setCopiedFromUserId(null);
                    setCopiedUserInfo(null);
                    setPresetCode("custom");
                  }}
                  className="text-[11px] text-muted-foreground hover:text-foreground underline"
                >
                  Clear user link
                </button>
              )}
            </div>
            <p className="text-[11px] text-muted-foreground">
              Pick an Employee, Manager, or Admin to mirror their safe operational permissions for AI (forbidden admin/settings/balance-adjust permissions are automatically stripped). You can still edit any checkbox below afterwards.
            </p>
            <div className="flex flex-col sm:flex-row gap-2">
              <select
                value={selectedCopyUserId}
                onChange={(e) => setSelectedCopyUserId(e.target.value)}
                disabled={isLoadingUsers}
                className="flex h-9 flex-1 rounded-md border border-input bg-background px-3 py-1.5 text-xs ring-offset-background focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2"
              >
                <option value="">
                  {isLoadingUsers ? "Loading users..." : "Select a user to copy permissions from..."}
                </option>
                {copyableUsers.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.full_name} (@{u.username}) — {u.role_name} ({u.assignable_permissions.length} assignable perms)
                  </option>
                ))}
              </select>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={applyCopyFromUser}
                disabled={!selectedCopyUserId || isLoadingUsers}
                className="gap-1.5 shrink-0"
              >
                <Copy className="h-3.5 w-3.5" />
                Copy User Permissions
              </Button>
            </div>

            {copiedUserInfo && (
              <div className="rounded-lg border border-sky-500/30 bg-sky-500/10 px-3 py-2 text-[11px] text-sky-700 dark:text-sky-300 space-y-1">
                <div>
                  Copied <strong>{copiedUserInfo.assignable_permissions.length}</strong> assignable permissions from{" "}
                  <strong>{copiedUserInfo.full_name}</strong> ({copiedUserInfo.role_name}).
                </div>
                {copiedUserInfo.excluded_forbidden_permissions.length > 0 && (
                  <div className="text-amber-700 dark:text-amber-300">
                    Automatically excluded {copiedUserInfo.excluded_forbidden_permissions.length} restricted/forbidden permissions:{" "}
                    <code className="font-mono text-[10px]">
                      {copiedUserInfo.excluded_forbidden_permissions.join(", ")}
                    </code>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Security Warnings */}
          <div className="rounded-xl border border-border/70 bg-muted/40 px-3.5 py-2.5 flex items-start gap-2.5 text-xs text-muted-foreground">
            <Lock className="h-4 w-4 text-emerald-500 shrink-0 mt-0.5" />
            <span>
              <strong>Hard Guardrails Always Active:</strong> Permanent Hard-Deletes, Direct Balance Adjustments, User/Role/Settings changes, and MCP Key Management are permanently blocked for all API keys.
            </span>
          </div>

          {hasEditOrDelete && (
            <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3.5 py-2.5 flex items-start gap-2.5 text-xs text-amber-700 dark:text-amber-300">
              <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
              <span>
                You have enabled <strong>Edit</strong> or <strong>Soft-Delete</strong> permissions. Only enable these if you explicitly want AI agents to modify or soft-delete existing vouchers.
              </span>
            </div>
          )}

          {/* Permission Matrix */}
          <div className="space-y-3">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <Label>Fine-Grained Manual Permissions</Label>
              <div className="relative w-full sm:w-64">
                <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2" />
                <Input
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search permissions..."
                  className="pl-8 pr-8 h-8 text-xs"
                />
                {searchQuery && (
                  <button
                    type="button"
                    onClick={() => setSearchQuery("")}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            </div>

            <div className="space-y-3 max-h-72 overflow-y-auto pr-1">
              {groupedModules.map((group) => (
                <div
                  key={group.module}
                  className="rounded-xl border border-border/60 bg-card/50 p-3 space-y-2.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-bold uppercase tracking-wide text-foreground">
                      {group.label}
                    </span>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => setModuleQuick(group.perms, "view_create")}
                        className="text-[11px] px-2 py-0.5 rounded-md border border-border/60 hover:bg-muted transition-colors"
                      >
                        View + Create
                      </button>
                      <button
                        type="button"
                        onClick={() => setModuleQuick(group.perms, "all")}
                        className="text-[11px] px-2 py-0.5 rounded-md border border-border/60 hover:bg-muted transition-colors"
                      >
                        All
                      </button>
                      <button
                        type="button"
                        onClick={() => setModuleQuick(group.perms, "clear")}
                        className="text-[11px] px-2 py-0.5 rounded-md border border-border/60 text-muted-foreground hover:bg-muted transition-colors"
                      >
                        Clear
                      </button>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                    {group.perms.map((perm) => {
                      const checked = selectedSet.has(perm.code);
                      return (
                        <button
                          key={perm.code}
                          type="button"
                          onClick={() => togglePermission(perm.code)}
                          className={`flex items-start gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors ${
                            checked
                              ? "border-primary/50 bg-primary/5"
                              : "border-border/40 hover:border-border bg-background/40"
                          }`}
                        >
                          {checked ? (
                            <CheckSquare className="h-4 w-4 text-primary shrink-0 mt-0.5" />
                          ) : (
                            <Square className="h-4 w-4 text-muted-foreground shrink-0 mt-0.5" />
                          )}
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center justify-between gap-1.5">
                              <span className="text-xs font-medium truncate">{perm.name}</span>
                              <span
                                className={`text-[10px] px-1.5 py-0 rounded border capitalize shrink-0 ${
                                  CATEGORY_BADGE_CLASS[perm.category] || ""
                                }`}
                              >
                                {perm.category}
                              </span>
                            </div>
                            <p className="text-[10px] text-muted-foreground truncate">
                              {perm.code}
                            </p>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </form>

        <DialogFooter className="px-6 py-4 border-t border-border/60 bg-muted/20 gap-2">
          <Button
            type="button"
            variant="outline"
            onClick={() => onOpenChange(false)}
            disabled={isPending}
          >
            Cancel
          </Button>
          <Button
            type="button"
            onClick={handleSubmit}
            disabled={isPending}
            className="gap-2"
          >
            {isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            {isEdit ? "Save Changes" : "Create API Key"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
