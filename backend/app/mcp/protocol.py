import json
from typing import Any, Dict, List, Optional, Union
from sqlalchemy.ext.asyncio import AsyncSession

from app.mcp.tools import McpExecutionContext, execute_tool, get_visible_tools

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

MCP_SERVER_INSTRUCTIONS = (
    "You are connected to the next_egg Business Management System MCP Server. "
    "Key rules:\n"
    "1. NEVER invent customer, product, supplier, farm, or expense category IDs. "
    "All write tools resolve names, codes, and customer physical ledger page numbers (e.g. '12'). "
    "If a lookup is ambiguous or missing, present the candidates to the user and ask for confirmation.\n"
    "2. For daily bulk entries (sales, collections, expenses, cash-outs) or when the user provides "
    "counted physical cash in hand, ALWAYS run `reconcile_daily_cash` first (dry-run) to show the "
    "projected Cash in Hand and product cash/due unit tally, get user confirmation, and then call "
    "`commit_daily_batch` once with a unique `idempotency_key`.\n"
    "3. Permanent hard-deletes and user/role/settings/balance-adjustment operations are blocked."
)

DAILY_WORKFLOW_GUIDE = """# next_egg Daily Entry & Cash-in-Hand Workflow

1. Parse the user's daily notes (sales, due sales, customer collections, expenses, cash-outs, and optional physical cash count).
2. Call `reconcile_daily_cash` (dry-run) with:
   - `target_date` (YYYY-MM-DD, optional; defaults to today in business timezone)
   - `physical_cash_in_hand` (if the user gave their counted cash)
   - `sales`, `collections`, `expenses`, `cash_outs`
3. Inspect the dry-run output:
   - If `errors` or `ambiguities` are non-empty, ask the user to clarify (e.g., which customer on page 12 vs name, or whether to create a missing customer if permitted).
   - Compare `projected_cash_in_hand` vs `physical_cash_in_hand` (`EXACT_MATCH`, `CASH_SURPLUS`, or `CASH_SHORTAGE`) and show the product cash/due unit tally (`product_units_breakdown`).
4. Once the user confirms, call `commit_daily_batch` with the same items and a unique `idempotency_key` (e.g., `daily-2026-11-23-batch-1`).
"""


def _ok(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _err(req_id: Any, code: int, message: str, data: Any = None) -> Dict[str, Any]:
    error_obj: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error_obj["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": error_obj}


async def handle_jsonrpc_message(
    db: AsyncSession,
    ctx: McpExecutionContext,
    msg: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid JSON-RPC 2.0 Request")

    method = msg.get("method")
    params = msg.get("params") or {}
    has_id = "id" in msg and msg.get("id") is not None
    req_id = msg.get("id")

    # Notifications have no id and expect no JSON-RPC response body (HTTP 202)
    if not has_id or str(method).startswith("notifications/"):
        return None

    if method == "initialize":
        requested_ver = params.get("protocolVersion") if isinstance(params, dict) else None
        negotiated = (
            requested_ver
            if requested_ver in SUPPORTED_PROTOCOL_VERSIONS
            else DEFAULT_PROTOCOL_VERSION
        )
        return _ok(
            req_id,
            {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                    "prompts": {"listChanged": False},
                },
                "serverInfo": {
                    "name": "next-egg-mcp",
                    "version": "1.0.0",
                },
                "instructions": MCP_SERVER_INSTRUCTIONS,
            },
        )

    if method == "ping":
        return _ok(req_id, {})

    if method == "tools/list":
        visible = get_visible_tools(ctx.permissions)
        return _ok(req_id, {"tools": [t.to_mcp_schema() for t in visible]})

    if method == "tools/call":
        if not isinstance(params, dict) or not params.get("name"):
            return _err(req_id, -32602, "Invalid params: 'name' is required for tools/call")
        tool_name = str(params["name"])
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _err(req_id, -32602, "Invalid params: 'arguments' must be an object")

        result_dict, is_error = await execute_tool(db, ctx, tool_name, arguments)
        serialized_text = json.dumps(result_dict, ensure_ascii=False, indent=2, default=str)
        safe_structured = json.loads(serialized_text)
        return _ok(
            req_id,
            {
                "content": [
                    {
                        "type": "text",
                        "text": serialized_text,
                    }
                ],
                "structuredContent": safe_structured,
                "isError": is_error,
            },
        )

    if method == "resources/list":
        return _ok(
            req_id,
            {
                "resources": [
                    {
                        "uri": "egg://guide/daily-workflow",
                        "name": "Daily Entry & Cash Reconciliation Workflow",
                        "description": "Step-by-step instructions for entering daily sales/collections/expenses and matching physical cash in hand.",
                        "mimeType": "text/markdown",
                    },
                    {
                        "uri": "egg://key/permissions",
                        "name": "Active API Key Scope & Permissions",
                        "description": "Shows the current MCP API key name, actor identity, and allowed permission codes.",
                        "mimeType": "application/json",
                    },
                ]
            },
        )

    if method == "resources/read":
        uri = params.get("uri") if isinstance(params, dict) else None
        if uri == "egg://guide/daily-workflow":
            return _ok(
                req_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "text/markdown",
                            "text": DAILY_WORKFLOW_GUIDE,
                        }
                    ]
                },
            )
        if uri == "egg://key/permissions":
            info = {
                "key_id": ctx.api_key_id,
                "key_name": ctx.api_key_name,
                "actor_name": ctx.actor_name,
                "permissions": sorted(list(ctx.permissions)),
                "visible_tools": [t.name for t in get_visible_tools(ctx.permissions)],
            }
            return _ok(
                req_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(info, indent=2),
                        }
                    ]
                },
            )
        return _err(req_id, -32002, f"Resource not found: {uri}")

    if method == "prompts/list":
        return _ok(
            req_id,
            {
                "prompts": [
                    {
                        "name": "daily_entry_and_reconcile",
                        "description": "Parse raw daily sales, due collections, expenses, and cash-outs, verify against physical cash in hand, and commit atomically after user confirmation.",
                        "arguments": [
                            {
                                "name": "raw_notes",
                                "description": "Raw text or summary of today's transactions",
                                "required": True,
                            },
                            {
                                "name": "physical_cash_in_hand",
                                "description": "Optional counted physical cash amount",
                                "required": False,
                            },
                            {
                                "name": "target_date",
                                "description": "Optional business date YYYY-MM-DD",
                                "required": False,
                            },
                        ],
                    },
                    {
                        "name": "end_of_day_cash_check",
                        "description": "Audit today's Cash Book, daily cash report, and product stock cash/due breakdown.",
                        "arguments": [
                            {
                                "name": "target_date",
                                "description": "Optional YYYY-MM-DD date",
                                "required": False,
                            }
                        ],
                    },
                ]
            },
        )

    if method == "prompts/get":
        p_name = params.get("name") if isinstance(params, dict) else None
        p_args = (params.get("arguments") or {}) if isinstance(params, dict) else {}
        if p_name == "daily_entry_and_reconcile":
            raw_notes = p_args.get("raw_notes", "")
            phys = p_args.get("physical_cash_in_hand", "not provided")
            tdate = p_args.get("target_date", "today")
            return _ok(
                req_id,
                {
                    "description": "Parse, dry-run reconcile cash in hand, and commit after confirmation",
                    "messages": [
                        {
                            "role": "user",
                            "content": {
                                "type": "text",
                                "text": (
                                    f"Please process these daily entries for date={tdate} (physical cash in hand: {phys}).\n"
                                    f"First run `reconcile_daily_cash` (dry-run), resolve any ambiguous customers/products "
                                    f"(using physical page numbers or names), show me the Cash-in-Hand match & product cash/due units, "
                                    f"and wait for my confirmation before calling `commit_daily_batch`.\n\nNotes:\n{raw_notes}"
                                ),
                            },
                        }
                    ],
                },
            )
        if p_name == "end_of_day_cash_check":
            tdate = p_args.get("target_date", "today")
            return _ok(
                req_id,
                {
                    "description": "Inspect Cash Book and daily report for end-of-day tally",
                    "messages": [
                        {
                            "role": "user",
                            "content": {
                                "type": "text",
                                "text": (
                                    f"Check `get_cash_book` and `get_daily_cash_report` for target_date={tdate}. "
                                    "Summarize cash sales, collections, expenses, cash-outs, closing cash_in_hand, and stock summary."
                                ),
                            },
                        }
                    ],
                },
            )
        return _err(req_id, -32602, f"Unknown prompt: {p_name}")

    return _err(req_id, -32601, f"Method not found: {method}")


async def process_mcp_payload(
    db: AsyncSession,
    ctx: McpExecutionContext,
    payload: Union[Dict[str, Any], List[Any]],
) -> Optional[Union[Dict[str, Any], List[Dict[str, Any]]]]:
    if isinstance(payload, list):
        if not payload:
            return _err(None, -32600, "Invalid empty JSON-RPC batch")
        responses = []
        for item in payload:
            res = await handle_jsonrpc_message(db, ctx, item)
            if res is not None:
                responses.append(res)
        return responses if responses else None

    if isinstance(payload, dict):
        return await handle_jsonrpc_message(db, ctx, payload)

    return _err(None, -32600, "Invalid JSON-RPC payload")
