"use client";

import { useState } from "react";
import { toast } from "sonner";
import { Bot, Check, Copy, KeyRound, ShieldAlert, Terminal } from "lucide-react";
import { McpToolMode } from "@/types";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

interface McpKeySecretModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  keyName: string;
  rawApiKey?: string | null;
  keyPrefix?: string;
  toolMode?: McpToolMode;
  endpointUrl: string;
  restBaseUrl: string;
}

export function McpKeySecretModal({
  open,
  onOpenChange,
  keyName,
  rawApiKey,
  keyPrefix,
  toolMode = "full",
  endpointUrl,
  restBaseUrl,
}: McpKeySecretModalProps) {
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const secretDisplay = rawApiKey || `${keyPrefix || "egg_mcp_"}<YOUR_SAVED_SECRET>`;
  const slmEndpointUrl = `${endpointUrl}?profile=slm`;

  const customAiSnippet = `# Next Egg AI / Small Language Model (Compact SLM) MCP Client
MCP_URL = "${toolMode === "slm_compact" ? endpointUrl : slmEndpointUrl}"
HEADERS = {
    "Content-Type": "application/json",
    "Authorization": "Bearer ${secretDisplay}",
}

# 1. Discover Compact AI Tools (<=16 focused tools, low-token schemas)
# POST MCP_URL {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}

# 2. Bootstrap Business Context (products, expense categories, cash_in_hand)
# POST MCP_URL {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_business_context", "arguments": {}}}`;

  const antigravityJson = JSON.stringify(
    {
      mcpServers: {
        next_egg: {
          serverUrl: endpointUrl,
          headers: {
            Authorization: `Bearer ${secretDisplay}`,
          },
        },
      },
    },
    null,
    2
  );

  const codexToml = `[mcp_servers.next_egg]
url = "${endpointUrl}"
http_headers = { Authorization = "Bearer ${secretDisplay}" }`;

  const claudeCursorJson = JSON.stringify(
    {
      mcpServers: {
        next_egg: {
          type: "http",
          url: endpointUrl,
          headers: {
            Authorization: `Bearer ${secretDisplay}`,
          },
        },
      },
    },
    null,
    2
  );

  const curlExample = `curl -s "${restBaseUrl}/accounts/cash-book" \\
  -H "Authorization: Bearer ${secretDisplay}"`;

  const copyText = async (id: string, text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      toast.success(`${label} copied to clipboard`);
      setTimeout(() => setCopiedId((prev) => (prev === id ? null : prev)), 2000);
    } catch {
      toast.error("Failed to copy to clipboard");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[90vh] overflow-y-auto rounded-2xl">
        <DialogHeader>
          <DialogTitle className="flex flex-wrap items-center gap-2">
            <KeyRound className="h-5 w-5 text-violet-500" />
            <span>{rawApiKey ? `Save Your MCP Secret Key — ${keyName}` : `AI Agent Setup Guide — ${keyName}`}</span>
            <Badge
              variant="outline"
              className={`text-[11px] gap-1 ${
                toolMode === "slm_compact"
                  ? "border-emerald-500/40 text-emerald-600 dark:text-emerald-400"
                  : ""
              }`}
            >
              <Bot className="h-3 w-3" />
              {toolMode === "slm_compact" ? "Compact AI (SLM)" : "Full MCP"}
            </Badge>
          </DialogTitle>
          <DialogDescription>
            Purpose-built for AI Agents — connect your Custom/Local AI model (Nemotron, Qwen), Antigravity, Codex, Claude, Cursor, or automation scripts.
          </DialogDescription>
        </DialogHeader>

        {rawApiKey ? (
          <div className="space-y-3">
            <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 flex items-start gap-2.5 text-xs text-amber-700 dark:text-amber-300">
              <ShieldAlert className="h-4 w-4 shrink-0 mt-0.5" />
              <span>
                <strong>Copy this API key now!</strong> For security, only the hashed key is stored on the server and this raw secret cannot be shown again (you can rotate it later if lost).
              </span>
            </div>

            <div className="flex items-center gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-3">
              <code className="flex-1 text-xs sm:text-sm font-mono break-all text-foreground select-all">
                {rawApiKey}
              </code>
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="shrink-0 gap-1.5"
                onClick={() => copyText("secret", rawApiKey, "API key")}
              >
                {copiedId === "secret" ? (
                  <>
                    <Check className="h-3.5 w-3.5 text-emerald-500" />
                    Copied
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" />
                    Copy Key
                  </>
                )}
              </Button>
            </div>
          </div>
        ) : (
          <div className="rounded-xl border border-border/60 bg-muted/40 px-4 py-3 text-xs text-muted-foreground">
            Existing key prefix: <code className="font-mono font-semibold text-foreground">{keyPrefix}...</code> — Replace the placeholder below with the secret you saved when creating or rotating this key.
          </div>
        )}

        <Tabs defaultValue={toolMode === "slm_compact" ? "custom_ai" : "antigravity"} className="w-full">
          <TabsList className="grid grid-cols-2 sm:grid-cols-5 w-full h-auto">
            <TabsTrigger value="custom_ai" className="text-xs py-1.5">Custom AI / SLM</TabsTrigger>
            <TabsTrigger value="antigravity" className="text-xs py-1.5">Antigravity</TabsTrigger>
            <TabsTrigger value="codex" className="text-xs py-1.5">Codex</TabsTrigger>
            <TabsTrigger value="claude" className="text-xs py-1.5">Claude / Cursor</TabsTrigger>
            <TabsTrigger value="curl" className="text-xs py-1.5">REST API</TabsTrigger>
          </TabsList>

          {[
            { id: "custom_ai", title: "Custom / Local AI Model (SLM Compact Profile)", code: customAiSnippet },
            { id: "antigravity", title: "Antigravity mcp_config.json", code: antigravityJson },
            { id: "codex", title: "Codex ~/.codex/config.toml", code: codexToml },
            { id: "claude", title: "Claude / Cursor mcp.json", code: claudeCursorJson },
            { id: "curl", title: "Direct REST API (curl)", code: curlExample },
          ].map((tab) => (
            <TabsContent key={tab.id} value={tab.id} className="space-y-2 mt-3">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-muted-foreground flex items-center gap-1.5">
                  <Terminal className="h-3.5 w-3.5" />
                  {tab.title}
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="h-7 px-2 text-xs gap-1.5"
                  onClick={() => copyText(tab.id, tab.code, tab.title)}
                >
                  {copiedId === tab.id ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-emerald-500" />
                      Copied
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" />
                      Copy Config
                    </>
                  )}
                </Button>
              </div>
              <pre className="rounded-xl border border-border/60 bg-slate-950 text-slate-100 p-3.5 text-xs font-mono overflow-x-auto leading-relaxed">
                {tab.code}
              </pre>
            </TabsContent>
          ))}
        </Tabs>

        <DialogFooter>
          <Button type="button" onClick={() => onOpenChange(false)}>
            Done
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
