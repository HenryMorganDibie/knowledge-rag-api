"""
Model Context Protocol server (Streamable HTTP transport, JSON responses).

Agents connect to POST /mcp with a bearer credential: a tenant API key, or
better, an end-user token so the agent can only see what that person may
see. Every tool call runs through the same tenant isolation, ACL filtering,
claim verification and receipt issuance as the REST API; an agent gets no
privileged path.

Implemented: initialize, notifications/initialized, ping, tools/list,
tools/call. The server is stateless, so it issues no Mcp-Session-Id and
offers no server-initiated stream (GET returns 405), as the transport allows.
"""

import json
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError

from api.routes.v1.query import run_ask, run_retrieve
from api.routes.v1.schemas import AskRequest, RetrieveRequest
from core.auth import Context, Principal, authenticate
from core.config import settings
from core.database import tenant_session
from core.security import limiter, rate_limit_identity

router = APIRouter()

SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "probative", "title": "Probative knowledge intelligence", "version": "2.0.0"}
INSTRUCTIONS = (
    "Probative answers questions from this organisation's own policies and procedures. Prefer ask_with_receipt "
    "for factual questions: every sentence is verified against the passage it cites, and the receipt ID lets a "
    "human audit the answer later. If the tool abstains, say the knowledge base does not cover the question; "
    "do not fill the gap from general knowledge."
)

# JSON-RPC error codes
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


class ToolError(Exception):
    pass


def _tool(name: str, title: str, description: str, schema: dict, scope: str, read_only: bool = True) -> dict:
    return {"name": name, "title": title, "description": description, "inputSchema": schema, "_scope": scope,
            "annotations": {"readOnlyHint": read_only, "openWorldHint": False}}


QUERY_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "The question, in natural language.", "maxLength": 1000},
        "top_k": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
        "sources": {"type": "array", "items": {"type": "string"}, "maxItems": 20,
                    "description": "Only use evidence from these registered source keys."},
        "as_of": {"type": "string", "format": "date-time",
                  "description": "Evaluate document effective dates at this instant (default now)."},
    },
    "required": ["query"],
}

TOOLS: List[dict] = [
    _tool("ask_with_receipt", "Ask with a verified, receipted answer",
          "Answer a question from the organisation's knowledge base. Every sentence carries a citation and is "
          "verified against it; unsupported sentences are removed. Returns the answer, citations (document, "
          "section, page, revision) and a signed receipt ID. Abstains when the knowledge base lacks evidence.",
          {**QUERY_SCHEMA, "properties": {**QUERY_SCHEMA["properties"], "verification": {
              "type": "string", "enum": ["strict", "annotate"], "default": "strict"}, "reconcile": {
              "type": "string", "enum": ["auto", "report", "off"], "default": "auto",
              "description": "When sources disagree: auto sets aside lower-precedence passages."}}}, "query"),
    _tool("search_knowledge", "Search the knowledge base",
          "Hybrid semantic and keyword search. Returns the most relevant passages with document title, section "
          "path, page and revision. Use for browsing or when you need the raw text.", QUERY_SCHEMA, "query"),
    _tool("get_receipt", "Get an answer receipt",
          "Fetch a receipt: verification verdicts, whether it is still current, and the exact text of each cited "
          "passage at the time of the answer.",
          {"type": "object", "properties": {"receipt_id": {"type": "string", "pattern": "^rcpt_[a-z2-7]{20,40}$"}},
           "required": ["receipt_id"]}, "query"),
    _tool("check_receipt_currency", "Check whether an answer is still current",
          "Report whether every passage a receipt cited still exists in the current revision of its document.",
          {"type": "object", "properties": {"receipt_id": {"type": "string"}}, "required": ["receipt_id"]}, "query"),
    _tool("list_drift_events", "List recent knowledge changes that invalidated answers",
          "Documents revised or withdrawn recently, with how many earlier answers each change made stale.",
          {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}}},
          "drift"),
    _tool("find_contradictions", "Find contradictions between documents",
          "Statements in different documents that disagree on a number, deadline or obligation.",
          {"type": "object", "properties": {"topic": {"type": "string", "maxLength": 500}}}, "drift"),
]


def visible_tools(principal: Principal) -> List[dict]:
    return [{k: v for k, v in t.items() if not k.startswith("_")} for t in TOOLS if principal.has(t["_scope"])]


def _text(data: Any) -> List[dict]:
    return [{"type": "text", "text": json.dumps(data, indent=2, ensure_ascii=False, default=str)}]


async def _call_tool(name: str, args: Dict[str, Any], principal: Principal) -> dict:
    tool = next((t for t in TOOLS if t["name"] == name), None)
    if tool is None:
        raise KeyError(name)
    if not principal.has(tool["_scope"]):
        raise ToolError(f"This credential lacks the '{tool['_scope']}' scope needed for {name}.")
    async with tenant_session(principal.tenant_id) as db:
        ctx = Context(principal=principal, db=db)
        handler: Callable = HANDLERS[name]
        return await handler(ctx, args)


async def _ask(ctx: Context, args: dict) -> dict:
    result = await run_ask(AskRequest(**{k: v for k, v in args.items() if k in ("query", "top_k", "verification", "sources", "as_of", "reconcile")}), ctx)
    receipt = result["receipt"]
    summary = {
        "answer": result["answer"], "abstained": result["abstained"],
        "verification": {k: result["verification"][k] for k in ("status", "claims_total", "claims_supported")},
        "citations": [{**{k: c.get(k) for k in ("index", "document_title", "section_path", "page", "revision_number",
                                                "excerpt", "record")},
                       "source": {k: (c.get("source") or {}).get(k) for k in ("key", "kind", "authority", "retrieved_at")}}
                      for c in result["citations"]],
        "reconciliation": {"set_aside": len(result["reconciliation"]["excluded"]),
                           "unresolved_conflicts": result["reconciliation"]["unresolved"]},
        "receipt_id": receipt["id"],
    }
    return {"content": _text(summary), "structuredContent": {**summary, "receipt": receipt}}


async def _search(ctx: Context, args: dict) -> dict:
    result = await run_retrieve(RetrieveRequest(**{k: v for k, v in args.items() if k in ("query", "top_k", "sources", "as_of")}), ctx)
    passages = [{k: c.get(k) for k in ("document_title", "section_path", "page", "revision_number", "content",
                                       "external_id")} for c in result["chunks"]]
    return {"content": _text({"passages": passages}), "structuredContent": {"passages": passages}}


async def _receipt(ctx: Context, args: dict) -> dict:
    from api.routes.v1.receipts import _load
    from receipts.service import receipt_view
    try:
        receipt, citations = await _load(ctx, str(args.get("receipt_id", "")))
    except HTTPException:
        raise ToolError("Receipt not found.")
    view = receipt_view(receipt, citations)
    return {"content": _text(view), "structuredContent": view}


async def _currency(ctx: Context, args: dict) -> dict:
    from api.routes.v1.receipts import _load
    from receipts.service import stale_citations
    try:
        receipt, _ = await _load(ctx, str(args.get("receipt_id", "")))
    except HTTPException:
        raise ToolError("Receipt not found.")
    stale = await stale_citations(ctx.db, ctx.tenant_id, receipt.payload.get("citations", []))
    out = {"receipt_id": receipt.id, "current": not stale,
           "stale_citations": [{"index": c["index"], "external_id": c.get("external_id")} for c in stale]}
    return {"content": _text(out), "structuredContent": out}


async def _drift(ctx: Context, args: dict) -> dict:
    from api.routes.v1.drift import list_drift_events
    out = await list_drift_events(status=None, affecting_answers=False, since=None,
                                  limit=int(args.get("limit", 10)), offset=0, ctx=ctx)
    return {"content": _text(out), "structuredContent": out}


async def _contradictions(ctx: Context, args: dict) -> dict:
    from api.routes.v1.drift import ContradictionRequest, contradictions
    out = await contradictions(ContradictionRequest(topic=args.get("topic") or None), ctx=ctx)
    return {"content": _text(out), "structuredContent": out}


HANDLERS = {"ask_with_receipt": _ask, "search_knowledge": _search, "get_receipt": _receipt,
            "check_receipt_currency": _currency, "list_drift_events": _drift, "find_contradictions": _contradictions}


def _error(id_: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


async def handle_message(msg: Any, principal: Principal) -> Optional[dict]:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _error(msg.get("id") if isinstance(msg, dict) else None, INVALID_REQUEST, "Invalid JSON-RPC request.")
    method, id_, params = msg["method"], msg.get("id"), msg.get("params") or {}
    is_notification = "id" not in msg
    if is_notification:
        return None   # notifications/initialized, notifications/cancelled: nothing to do for a stateless server
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
        return {"jsonrpc": "2.0", "id": id_, "result": {
            "protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": id_, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": id_, "result": {"tools": visible_tools(principal)}}
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(args, dict):
            return _error(id_, INVALID_PARAMS, "tools/call needs a tool name and an arguments object.")
        try:
            result = await _call_tool(name, args, principal)
            return {"jsonrpc": "2.0", "id": id_, "result": {**result, "isError": False}}
        except KeyError:
            return _error(id_, INVALID_PARAMS, f"Unknown tool: {name}")
        except (ToolError, ValidationError, ValueError) as e:
            message = str(e) if isinstance(e, ToolError) else f"Invalid arguments: {e}"
            return {"jsonrpc": "2.0", "id": id_, "result": {"content": [{"type": "text", "text": message}],
                                                            "isError": True}}
        except HTTPException as e:
            return {"jsonrpc": "2.0", "id": id_, "result": {"content": [{"type": "text", "text": str(e.detail)}],
                                                            "isError": True}}
    return _error(id_, METHOD_NOT_FOUND, f"Method not found: {method}")


@router.post("")
async def mcp_endpoint(request: Request):
    origin = request.headers.get("origin")
    if origin and origin not in settings.allowed_origins:
        # Browsers send Origin; refusing unknown ones blocks DNS-rebinding attacks on local deployments.
        return JSONResponse(status_code=403, content=_error(None, INVALID_REQUEST, "Origin not allowed."))
    principal = await authenticate(request)
    if principal is None:
        return JSONResponse(status_code=401, content=_error(None, INVALID_REQUEST, "Bearer credential required."),
                            headers={"WWW-Authenticate": 'Bearer realm="probative"'})
    if not principal.has("query"):
        return JSONResponse(status_code=403, content=_error(None, INVALID_REQUEST, "Credential lacks the 'query' scope."))
    retry = limiter.check(f"mcp:{rate_limit_identity(request)}", settings.RATE_LIMIT_QUERY_PER_MINUTE)
    if retry is not None:
        return JSONResponse(status_code=429, content=_error(None, INTERNAL_ERROR, "Rate limit exceeded."),
                            headers={"Retry-After": str(retry)})
    try:
        body = json.loads(await request.body())
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JSONResponse(status_code=400, content=_error(None, PARSE_ERROR, "Parse error."))
    if isinstance(body, list):
        replies = [r for r in [await handle_message(m, principal) for m in body] if r is not None]
        return JSONResponse(replies) if replies else Response(status_code=202)
    reply = await handle_message(body, principal)
    if reply is None:
        return Response(status_code=202)
    return JSONResponse(reply)


@router.get("")
async def mcp_stream_not_offered():
    return Response(status_code=405, headers={"Allow": "POST"})
