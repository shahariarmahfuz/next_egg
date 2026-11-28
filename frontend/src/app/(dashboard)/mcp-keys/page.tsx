"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { format } from "date-fns";
import { toast } from "sonner";
import {
  Activity,
  Bot,
  Check,
  Code2,
  Copy,
  KeyRound,
  Loader2,
  Plus,
  Power,
  RefreshCw,
  Search,
  Settings2,
  ShieldAlert,
  Trash2,
  Users,
} from "lucide-react";
import { mcpKeyService } from "@/services/api";
import { McpKeyCreateResponse, McpKeyItem, McpToolMode } from "@/types";
import { HasPermission } from "@/providers/auth-provider";
import { PageHeader } from "@/components/common/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { McpKeyFormModal } from "@/components/mcp/mcp-key-form-modal";
import { McpKeySecretModal } from "@/components/mcp/mcp-key-secret-modal";

export default function McpKeysPage() {
  const queryClient = useQueryClient();

  const [activeTab, setActiveTab] = useState("keys");
  const [isFormOpen, setIsFormOpen] = useState(false);
  const [editingKey, setEditingKey] = useState<McpKeyItem | null>(null);

  const [secretModalState, setSecretModalState] = useState<{
    open: boolean;
    keyName: string;
    rawApiKey?: string | null;
    keyPrefix?: string;
    toolMode?: McpToolMode;
  }>({ open: false, keyName: "" });

  const [confirmRotateKey, setConfirmRotateKey] = useState<McpKeyItem | null>(null);
  const [confirmRevokeKey, setConfirmRevokeKey] = useState<McpKeyItem | null>(null);
  const [copiedEndpoint, setCopiedEndpoint] = useState(false);

  // Activity Log Filters
  const [activityKeyId, setActivityKeyId] = useState("all");
  const [activityStatus, setActivityStatus] = useState("all");
  const [activityToolSearch, setActivityToolSearch] = useState("");
  const [activityPage, setActivityPage] = useState(1);

  const origin = typeof window !== "undefined" ? window.location.origin : "https://your-domain.com";

  const { data: metaRes } = useQuery({
    queryKey: ["mcp-keys-meta"],
    queryFn: () => mcpKeyService.getMeta(),
  });
  const meta = metaRes?.data;

  const endpointUrl = `${origin}${meta?.endpoint_path || "/api/v1/mcp"}`;
  const restBaseUrl = `${origin}/api/v1`;

  const { data: keysRes, isLoading: isLoadingKeys } = useQuery({
    queryKey: ["mcp-keys"],
    queryFn: () => mcpKeyService.listKeys(),
  });
  const keys: McpKeyItem[] = keysRes?.data || [];

  const { data: activityRes, isLoading: isLoadingActivity } = useQuery({
    queryKey: [
      "mcp-keys-activity",
      activityKeyId,
      activityStatus,
      activityToolSearch,
      activityPage,
    ],
    queryFn: () =>
      mcpKeyService.getActivity({
        key_id: activityKeyId !== "all" ? activityKeyId : undefined,
        status_filter: activityStatus !== "all" ? activityStatus : undefined,
        tool_name: activityToolSearch.trim() || undefined,
        page: activityPage,
        size: 20,
      }),
    enabled: activeTab === "activity",
  });

  const toggleActiveMutation = useMutation({
    mutationFn: (item: McpKeyItem) =>
      mcpKeyService.updateKey(item.id, { is_active: !item.is_active }),
    onSuccess: (_, item) => {
      toast.success(`Key "${item.name}" ${item.is_active ? "disabled" : "enabled"}`);
      queryClient.invalidateQueries({ queryKey: ["mcp-keys"] });
      queryClient.invalidateQueries({ queryKey: ["mcp-keys-activity"] });
    },
    onError: (err: any) => {
      toast.error(err?.message || "Failed to update key state");
    },
  });

  const rotateMutation = useMutation({
    mutationFn: (id: string) => mcpKeyService.rotateKey(id),
    onSuccess: (res) => {
      setConfirmRotateKey(null);
      if (res.success && res.data) {
        toast.success("API key rotated successfully");
        queryClient.invalidateQueries({ queryKey: ["mcp-keys"] });
        queryClient.invalidateQueries({ queryKey: ["mcp-keys-activity"] });
        setSecretModalState({
          open: true,
          keyName: res.data.key.name,
          rawApiKey: res.data.raw_api_key,
          keyPrefix: res.data.key.key_prefix,
          toolMode: res.data.key.tool_mode,
        });
      }
    },
    onError: (err: any) => {
      toast.error(err?.message || "Failed to rotate key");
    },
  });

  const revokeMutation = useMutation({
    mutationFn: (id: string) => mcpKeyService.revokeKey(id),
    onSuccess: () => {
      setConfirmRevokeKey(null);
      toast.success("MCP API key revoked permanently");
      queryClient.invalidateQueries({ queryKey: ["mcp-keys"] });
      queryClient.invalidateQueries({ queryKey: ["mcp-keys-activity"] });
    },
    onError: (err: any) => {
      toast.error(err?.message || "Failed to revoke key");
    },
  });

  const presetLabelMap = useMemo(() => {
    const m = new Map<string, string>();
    for (const p of meta?.presets || []) {
      m.set(p.code, p.name);
    }
    return m;
  }, [meta]);

  const handleCopyEndpoint = async () => {
    try {
      await navigator.clipboard.writeText(endpointUrl);
      setCopiedEndpoint(true);
      toast.success("MCP Endpoint URL copied");
      setTimeout(() => setCopiedEndpoint(false), 2000);
    } catch {
      toast.error("Failed to copy URL");
    }
  };

  const handleCreated = (created: McpKeyCreateResponse) => {
    queryClient.invalidateQueries({ queryKey: ["mcp-keys"] });
    queryClient.invalidateQueries({ queryKey: ["mcp-keys-activity"] });
    setSecretModalState({
      open: true,
      keyName: created.key.name,
      rawApiKey: created.raw_api_key,
      keyPrefix: created.key.key_prefix,
      toolMode: created.key.tool_mode,
    });
  };

  const handleUpdated = () => {
    queryClient.invalidateQueries({ queryKey: ["mcp-keys"] });
    queryClient.invalidateQueries({ queryKey: ["mcp-keys-activity"] });
  };

  const renderStatusBadge = (item: McpKeyItem) => {
    if (item.revoked_at) {
      return <Badge variant="destructive">Revoked</Badge>;
    }
    if (item.is_expired) {
      return <Badge variant="warning">Expired</Badge>;
    }
    if (!item.is_active) {
      return <Badge variant="secondary">Disabled</Badge>;
    }
    return <Badge variant="success">Active</Badge>;
  };

  const activityItems = activityRes?.data?.items || [];
  const activityTotalPages = activityRes?.data?.pages || 0;

  return (
    <HasPermission
      code="mcp_key.manage"
      fallback={
        <div className="p-8 text-center text-destructive font-medium">
          Access Denied: Only System Owner (or authorized administrators) can manage MCP & API Keys.
        </div>
      }
    >
      <div className="space-y-6">
        <PageHeader
          title="AI & MCP API Keys"
          description="Purpose-built MCP server for AI agents (Custom/Local 4B AI models in Compact SLM mode as well as Antigravity, Codex, and Claude). Copy permissions from any user or pick a safe AI preset."
          action={
            <Button
              onClick={() => {
                setEditingKey(null);
                setIsFormOpen(true);
              }}
              className="rounded-xl gap-2 shadow-xs"
            >
              <Plus className="h-4 w-4" />
              Create MCP Key
            </Button>
          }
        />

        {/* Remote MCP Endpoint Card */}
        <Card className="border-violet-500/20 bg-violet-500/5 rounded-2xl">
          <CardContent className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="space-y-1 min-w-0">
              <div className="flex items-center gap-2 text-xs font-semibold text-violet-600 dark:text-violet-400">
                <Bot className="h-4 w-4" />
                Remote Streamable HTTP MCP Server (Built for AI Agents &amp; Local SLMs)
              </div>
              <code className="text-xs sm:text-sm font-mono break-all text-foreground block">
                {endpointUrl}
              </code>
              <p className="text-[11px] text-muted-foreground">
                Supports zero-math Bangla daily workflows (cash-sale remainder, customer snapshot, collection vs cash-out status) and <code className="font-mono">?profile=slm</code> for small 4B AI models.
              </p>
            </div>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={handleCopyEndpoint}
              className="shrink-0 gap-1.5 rounded-xl"
            >
              {copiedEndpoint ? (
                <>
                  <Check className="h-3.5 w-3.5 text-emerald-500" />
                  Copied URL
                </>
              ) : (
                <>
                  <Copy className="h-3.5 w-3.5" />
                  Copy Endpoint
                </>
              )}
            </Button>
          </CardContent>
        </Card>

        <Tabs value={activeTab} onValueChange={setActiveTab} className="space-y-4">
          <TabsList className="rounded-xl">
            <TabsTrigger value="keys" className="gap-2 rounded-lg">
              <KeyRound className="h-4 w-4" />
              API Keys ({keys.length})
            </TabsTrigger>
            <TabsTrigger value="activity" className="gap-2 rounded-lg">
              <Activity className="h-4 w-4" />
              MCP Activity Log
            </TabsTrigger>
          </TabsList>

          {/* TAB 1: API KEYS */}
          <TabsContent value="keys" className="space-y-4">
            {isLoadingKeys ? (
              <div className="grid grid-cols-1 gap-4">
                {Array.from({ length: 3 }).map((_, idx) => (
                  <Skeleton key={idx} className="h-36 rounded-2xl" />
                ))}
              </div>
            ) : keys.length === 0 ? (
              <Card className="rounded-2xl border-dashed">
                <CardContent className="p-10 text-center space-y-3">
                  <KeyRound className="h-10 w-10 text-violet-500 mx-auto opacity-80" />
                  <h3 className="text-base font-semibold">No MCP & API Keys yet</h3>
                  <p className="text-sm text-muted-foreground max-w-md mx-auto">
                    Create an add-only MCP key to let Antigravity or Codex enter daily sales, collections, expenses, and verify physical Cash in Hand in seconds.
                  </p>
                  <Button
                    onClick={() => {
                      setEditingKey(null);
                      setIsFormOpen(true);
                    }}
                    className="gap-2 rounded-xl"
                  >
                    <Plus className="h-4 w-4" />
                    Create Your First Key
                  </Button>
                </CardContent>
              </Card>
            ) : (
              <div className="grid grid-cols-1 gap-4">
                {keys.map((item) => {
                  const isRevoked = Boolean(item.revoked_at);
                  const presetName =
                    (item.preset_code && presetLabelMap.get(item.preset_code)) ||
                    (item.preset_code === "user_copy"
                      ? "Copied from User"
                      : item.preset_code === "custom"
                      ? "Custom Permissions"
                      : "Custom");
                  const isSlm = item.tool_mode === "slm_compact";

                  return (
                    <Card
                      key={item.id}
                      className={`rounded-2xl border transition-all ${
                        isRevoked ? "opacity-70 bg-muted/20" : "border-border/70 bg-card/70"
                      }`}
                    >
                      <CardHeader className="p-4 sm:p-5 pb-3 flex flex-col sm:flex-row sm:items-start justify-between gap-3">
                        <div className="space-y-1.5 min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <CardTitle className="text-base font-bold">{item.name}</CardTitle>
                            {renderStatusBadge(item)}
                            <Badge
                              variant="outline"
                              className={`text-[11px] gap-1 ${
                                isSlm
                                  ? "border-emerald-500/40 text-emerald-600 dark:text-emerald-400"
                                  : "border-border"
                              }`}
                            >
                              {isSlm ? "Compact AI (SLM)" : "Full MCP"}
                            </Badge>
                            <Badge variant="outline" className="text-[11px] font-mono">
                              {item.key_prefix}...
                            </Badge>
                            <Badge variant="outline" className="text-[11px] gap-1 border-violet-500/30 text-violet-600 dark:text-violet-400">
                              <Bot className="h-3 w-3" />
                              {item.service_user_name}
                            </Badge>
                          </div>
                          {item.description && (
                            <p className="text-xs text-muted-foreground">{item.description}</p>
                          )}
                        </div>

                        <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="h-8 text-xs gap-1.5 rounded-lg"
                            onClick={() =>
                              setSecretModalState({
                                open: true,
                                keyName: item.name,
                                rawApiKey: null,
                                keyPrefix: item.key_prefix,
                                toolMode: item.tool_mode,
                              })
                            }
                          >
                            <Code2 className="h-3.5 w-3.5" />
                            Setup Config
                          </Button>

                          {!isRevoked && (
                            <>
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                className="h-8 text-xs gap-1.5 rounded-lg"
                                onClick={() => {
                                  setEditingKey(item);
                                  setIsFormOpen(true);
                                }}
                              >
                                <Settings2 className="h-3.5 w-3.5" />
                                Permissions
                              </Button>

                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                className="h-8 text-xs gap-1.5 rounded-lg"
                                disabled={toggleActiveMutation.isPending}
                                onClick={() => toggleActiveMutation.mutate(item)}
                              >
                                <Power className="h-3.5 w-3.5" />
                                {item.is_active ? "Disable" : "Enable"}
                              </Button>

                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                className="h-8 text-xs gap-1.5 rounded-lg"
                                onClick={() => setConfirmRotateKey(item)}
                              >
                                <RefreshCw className="h-3.5 w-3.5" />
                                Rotate
                              </Button>

                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                className="h-8 text-xs gap-1.5 rounded-lg text-destructive hover:text-destructive hover:bg-destructive/10"
                                onClick={() => setConfirmRevokeKey(item)}
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                                Revoke
                              </Button>
                            </>
                          )}
                        </div>
                      </CardHeader>

                      <CardContent className="px-4 sm:px-5 pb-4 pt-0">
                        <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 text-xs text-muted-foreground pt-3 border-t border-border/50">
                          <span>
                            Scope: <strong className="text-foreground">{presetName}</strong> ({item.permissions.length} perms)
                          </span>
                          {item.copied_from_user_name && (
                            <span className="inline-flex items-center gap-1">
                              <Users className="h-3 w-3 text-sky-500" />
                              Copied from: <strong className="text-foreground">{item.copied_from_user_name}</strong>
                            </span>
                          )}
                          <span>
                            Calls: <strong className="text-foreground">{item.usage_count}</strong>
                          </span>
                          <span>
                            Last used:{" "}
                            <strong className="text-foreground">
                              {item.last_used_at
                                ? format(new Date(item.last_used_at), "dd MMM yyyy, hh:mm a")
                                : "Never"}
                            </strong>
                          </span>
                          <span>
                            Expires:{" "}
                            <strong className="text-foreground">
                              {item.expires_at
                                ? format(new Date(item.expires_at), "dd MMM yyyy")
                                : "Never"}
                            </strong>
                          </span>
                        </div>
                      </CardContent>
                    </Card>
                  );
                })}
              </div>
            )}
          </TabsContent>

          {/* TAB 2: ACTIVITY LOG */}
          <TabsContent value="activity" className="space-y-4">
            <Card className="rounded-2xl">
              <CardContent className="p-4 flex flex-col sm:flex-row gap-3">
                <div className="relative flex-1">
                  <Search className="h-4 w-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2" />
                  <Input
                    value={activityToolSearch}
                    onChange={(e) => {
                      setActivityToolSearch(e.target.value);
                      setActivityPage(1);
                    }}
                    placeholder="Filter by tool name or summary..."
                    className="pl-9"
                  />
                </div>

                <select
                  value={activityKeyId}
                  onChange={(e) => {
                    setActivityKeyId(e.target.value);
                    setActivityPage(1);
                  }}
                  className="flex h-10 rounded-md border border-input bg-background px-3 py-2 text-sm sm:w-52"
                >
                  <option value="all">All API Keys</option>
                  {keys.map((k) => (
                    <option key={k.id} value={k.id}>
                      {k.name}
                    </option>
                  ))}
                </select>

                <select
                  value={activityStatus}
                  onChange={(e) => {
                    setActivityStatus(e.target.value);
                    setActivityPage(1);
                  }}
                  className="flex h-10 rounded-md border border-input bg-background px-3 py-2 text-sm sm:w-36"
                >
                  <option value="all">All Status</option>
                  <option value="success">Success</option>
                  <option value="error">Error</option>
                </select>
              </CardContent>
            </Card>

            {isLoadingActivity ? (
              <Skeleton className="h-64 rounded-2xl" />
            ) : activityItems.length === 0 ? (
              <Card className="rounded-2xl">
                <CardContent className="p-8 text-center text-sm text-muted-foreground">
                  No MCP tool executions or key events match the current filters.
                </CardContent>
              </Card>
            ) : (
              <Card className="rounded-2xl overflow-hidden">
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead className="bg-muted/50 border-b border-border/60 text-xs text-muted-foreground">
                      <tr>
                        <th className="text-left font-semibold px-4 py-3">Timestamp</th>
                        <th className="text-left font-semibold px-4 py-3">Key</th>
                        <th className="text-left font-semibold px-4 py-3">Tool / Action</th>
                        <th className="text-left font-semibold px-4 py-3">Status</th>
                        <th className="text-left font-semibold px-4 py-3">Summary</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border/50">
                      {activityItems.map((log) => (
                        <tr key={log.id} className="hover:bg-muted/30">
                          <td className="px-4 py-3 text-xs text-muted-foreground whitespace-nowrap">
                            {format(new Date(log.created_at), "dd MMM yyyy, hh:mm:ss a")}
                          </td>
                          <td className="px-4 py-3 text-xs font-medium whitespace-nowrap">
                            {log.mcp_key_name}
                          </td>
                          <td className="px-4 py-3 font-mono text-xs whitespace-nowrap">
                            {log.tool_name}
                          </td>
                          <td className="px-4 py-3 whitespace-nowrap">
                            <Badge variant={log.status === "error" ? "destructive" : "success"}>
                              {log.status}
                            </Badge>
                          </td>
                          <td className="px-4 py-3 text-xs text-muted-foreground max-w-md truncate">
                            {log.summary || log.action}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {activityTotalPages > 1 && (
                  <div className="flex items-center justify-between px-4 py-3 border-t border-border/60 text-xs">
                    <span className="text-muted-foreground">
                      Page {activityPage} of {activityTotalPages}
                    </span>
                    <div className="flex items-center gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={activityPage <= 1}
                        onClick={() => setActivityPage((p) => Math.max(1, p - 1))}
                      >
                        Previous
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={activityPage >= activityTotalPages}
                        onClick={() => setActivityPage((p) => p + 1)}
                      >
                        Next
                      </Button>
                    </div>
                  </div>
                )}
              </Card>
            )}
          </TabsContent>
        </Tabs>

        {/* Create / Edit Permissions Modal */}
        <McpKeyFormModal
          open={isFormOpen}
          onOpenChange={setIsFormOpen}
          meta={meta}
          editingKey={editingKey}
          onCreated={handleCreated}
          onUpdated={handleUpdated}
        />

        {/* One-Time Secret & Setup Modal */}
        <McpKeySecretModal
          open={secretModalState.open}
          onOpenChange={(open) => setSecretModalState((prev) => ({ ...prev, open }))}
          keyName={secretModalState.keyName}
          rawApiKey={secretModalState.rawApiKey}
          keyPrefix={secretModalState.keyPrefix}
          toolMode={secretModalState.toolMode}
          endpointUrl={endpointUrl}
          restBaseUrl={restBaseUrl}
        />

        {/* Confirm Rotate Dialog */}
        <Dialog
          open={Boolean(confirmRotateKey)}
          onOpenChange={(open) => {
            if (!open) setConfirmRotateKey(null);
          }}
        >
          <DialogContent className="rounded-2xl max-w-md">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2">
                <RefreshCw className="h-5 w-5 text-amber-500" />
                Rotate API Key?
              </DialogTitle>
              <DialogDescription>
                Rotating <strong>{confirmRotateKey?.name}</strong> generates a new secret immediately and invalidates the old secret. Connected AI agents will need the updated config.
              </DialogDescription>
            </DialogHeader>
            <DialogFooter className="gap-2">
              <Button type="button" variant="outline" onClick={() => setConfirmRotateKey(null)}>
                Cancel
              </Button>
              <Button
                type="button"
                disabled={rotateMutation.isPending}
                onClick={() => confirmRotateKey && rotateMutation.mutate(confirmRotateKey.id)}
                className="gap-2"
              >
                {rotateMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                Confirm Rotate
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>

        {/* Confirm Revoke Dialog */}
        <Dialog
          open={Boolean(confirmRevokeKey)}
          onOpenChange={(open) => {
            if (!open) setConfirmRevokeKey(null);
          }}
        >
          <DialogContent className="rounded-2xl max-w-md">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2 text-destructive">
                <ShieldAlert className="h-5 w-5" />
                Revoke API Key Permanently?
              </DialogTitle>
              <DialogDescription>
                Revoking <strong>{confirmRevokeKey?.name}</strong> permanently disables this key and its bot actor (<code className="text-xs font-mono">{confirmRevokeKey?.service_user_name}</code>). Historical vouchers remain attributed in reports.
              </DialogDescription>
            </DialogHeader>
            <DialogFooter className="gap-2">
              <Button type="button" variant="outline" onClick={() => setConfirmRevokeKey(null)}>
                Cancel
              </Button>
              <Button
                type="button"
                variant="destructive"
                disabled={revokeMutation.isPending}
                onClick={() => confirmRevokeKey && revokeMutation.mutate(confirmRevokeKey.id)}
                className="gap-2"
              >
                {revokeMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                Revoke Permanently
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </div>
    </HasPermission>
  );
}
