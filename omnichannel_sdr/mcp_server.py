"""Native Model Context Protocol (MCP) stdio JSON-RPC 2.0 server."""

from __future__ import annotations

import json
import sys
from typing import Any, IO, Optional

from . import __version__
from .engine import GuardrailViolation, OmnichannelSDREngine
from .models import Channel

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_action_required",
        "description": "List all pending human-approval reply drafts with lead context.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_lead_thread",
        "description": "Retrieve unified cross-channel message history and stage for a lead.",
        "inputSchema": {
            "type": "object",
            "properties": {"lead_id": {"type": "string"}},
            "required": ["lead_id"],
        },
    },
    {
        "name": "approve_draft",
        "description": "Approve and dispatch a pending reply draft (with optional edited text).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "draft_id": {"type": "string"},
                "edited_reply": {"type": "string"},
            },
            "required": ["draft_id"],
        },
    },
    {
        "name": "reject_draft",
        "description": "Reject a pending reply draft and optionally snooze the lead.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "draft_id": {"type": "string"},
                "snooze_lead": {"type": "boolean"},
            },
            "required": ["draft_id"],
        },
    },
    {
        "name": "mark_dnc",
        "description": "Immediately mark a lead Do Not Contact across Email, LinkedIn, and WhatsApp.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lead_id": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["lead_id"],
        },
    },
    {
        "name": "ingest_reply",
        "description": "Ingest an inbound reply for a lead on email, linkedin, or whatsapp and triage it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lead_id": {"type": "string"},
                "channel": {"type": "string", "enum": ["email", "linkedin", "whatsapp"]},
                "body": {"type": "string"},
            },
            "required": ["lead_id", "channel", "body"],
        },
    },
    {
        "name": "pipeline_stats",
        "description": "Return unified lead pipeline stage counts and pending queue depth.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


class SDRMCPServer:
    """Handles MCP JSON-RPC 2.0 requests over stdin/stdout."""

    def __init__(self, engine: OmnichannelSDREngine) -> None:
        self.engine = engine

    def handle_request(self, req: dict[str, Any]) -> Optional[dict[str, Any]]:
        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params") or {}

        if method == "notifications/initialized":
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "omnichannel-ai-sdr", "version": __version__},
                },
            }

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

        if method == "tools/call":
            tool_name = params.get("name")
            args = params.get("arguments") or {}
            try:
                result_data = self._dispatch_tool(str(tool_name), args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(result_data, indent=2)}],
                        "isError": False,
                    },
                }
            except (KeyError, ValueError, GuardrailViolation) as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    },
                }

        if req_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> Any:
        if name == "list_action_required":
            out = []
            for d in self.engine.store.list_pending_drafts():
                lead = self.engine.store.get_lead(d.lead_id)
                out.append(
                    {
                        "draft_id": d.draft_id,
                        "lead_id": d.lead_id,
                        "lead_name": lead.full_name if lead else "",
                        "company": lead.company if lead else "",
                        "channel": d.channel.value,
                        "intent": d.intent.value,
                        "confidence": d.confidence,
                        "reasoning": d.reasoning,
                        "proposed_reply": d.proposed_reply,
                    }
                )
            return out

        if name == "get_lead_thread":
            lead = self.engine.store.get_lead(args["lead_id"])
            if lead is None:
                raise KeyError(f"Lead not found: {args['lead_id']}")
            return {
                "lead_id": lead.lead_id,
                "full_name": lead.full_name,
                "stage": lead.stage.value,
                "dnc": lead.dnc,
                "email_bounced": lead.email_bounced,
                "messages": [
                    {
                        "channel": m.channel.value,
                        "direction": m.direction,
                        "body": m.body,
                        "created_at": m.created_at,
                    }
                    for m in self.engine.store.list_thread(lead.lead_id)
                ],
            }

        if name == "approve_draft":
            msg = self.engine.approve_draft(
                args["draft_id"], edited_reply=args.get("edited_reply"), actor="mcp"
            )
            return {"status": "sent", "message_id": msg.message_id, "channel": msg.channel.value}

        if name == "reject_draft":
            draft = self.engine.reject_draft(
                args["draft_id"], snooze_lead=bool(args.get("snooze_lead", True)), actor="mcp"
            )
            return {"status": draft.status.value, "draft_id": draft.draft_id}

        if name == "mark_dnc":
            lead = self.engine.mark_lead_dnc(
                args["lead_id"], reason=args.get("reason", "MCP DNC"), actor="mcp"
            )
            return {"lead_id": lead.lead_id, "dnc": lead.dnc, "stage": lead.stage.value}

        if name == "ingest_reply":
            draft = self.engine.ingest_reply(
                args["lead_id"], Channel(args["channel"]), body=args["body"], provider="mcp"
            )
            return {
                "draft_id": draft.draft_id,
                "intent": draft.intent.value,
                "status": draft.status.value,
                "proposed_reply": draft.proposed_reply,
            }

        if name == "pipeline_stats":
            leads = self.engine.store.list_leads()
            return {
                "total_leads": len(leads),
                "pending_queue": len(self.engine.store.list_pending_drafts()),
                "pipeline": self.engine.store.pipeline_summary(),
            }

        raise ValueError(f"Unknown MCP tool: {name}")

    def serve_stdio(
        self,
        stdin: Optional[IO[str]] = None,
        stdout: Optional[IO[str]] = None,
    ) -> None:
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        for line in in_stream:
            raw = line.strip()
            if not raw:
                continue
            try:
                req = json.loads(raw)
            except json.JSONDecodeError:
                continue
            resp = self.handle_request(req)
            if resp is not None:
                out_stream.write(json.dumps(resp) + "\n")
                out_stream.flush()
