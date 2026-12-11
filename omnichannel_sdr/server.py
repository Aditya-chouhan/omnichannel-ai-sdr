"""Zero-dependency HTTP webhook/REST server and interactive Operator Triage Console."""

from __future__ import annotations

import json
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import urlparse

from .connectors import parse_provider_webhook, verify_hmac_sha256
from .engine import GuardrailViolation, OmnichannelSDREngine
from .models import Channel
from .store import SDRStore

OPERATOR_CONSOLE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Omnichannel AI SDR — Operator Triage Console</title>
  <style>
    :root {
      --bg: #FAF7F2;
      --surface: #FFFFFF;
      --ink: #1F1E1D;
      --muted: #6E675F;
      --border: #E8E2DA;
      --accent: #D97757;
      --green: #107C41;
      --red: #B91C1C;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", sans-serif;
      background: var(--bg);
      color: var(--ink);
      line-height: 1.5;
      padding: 32px 24px;
    }
    .container { max-width: 1120px; margin: 0 auto; }
    header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 24px;
      flex-wrap: wrap;
      gap: 12px;
    }
    h1 { font-size: 26px; font-weight: 700; letter-spacing: -0.02em; }
    .subtitle { font-size: 14px; color: var(--muted); }
    .stats-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: 14px;
      margin-bottom: 24px;
    }
    .stat-card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 16px 20px;
    }
    .stat-val { font-size: 28px; font-weight: 700; color: var(--accent); }
    .stat-lbl { font-size: 13px; color: var(--muted); margin-top: 2px; }
    .queue-list { display: flex; flex-direction: column; gap: 18px; }
    .draft-card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 20px;
      padding: 24px;
      box-shadow: 0 4px 16px rgba(31, 30, 29, 0.04);
    }
    .card-head {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 12px;
      margin-bottom: 14px;
      flex-wrap: wrap;
    }
    .lead-name { font-size: 18px; font-weight: 700; }
    .lead-meta { font-size: 13px; color: var(--muted); }
    .badges { display: flex; gap: 8px; flex-wrap: wrap; }
    .badge {
      font-size: 12px;
      font-weight: 600;
      padding: 4px 10px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--bg);
    }
    .badge-intent { background: #FDF0EB; color: var(--accent); border-color: #F4CFC2; }
    .thread {
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 14px;
      margin-bottom: 14px;
      max-height: 220px;
      overflow-y: auto;
    }
    .msg { padding: 8px 0; border-bottom: 1px solid var(--border); font-size: 13px; }
    .msg:last-child { border-bottom: none; }
    .msg-meta { font-weight: 600; font-size: 12px; color: var(--muted); margin-bottom: 2px; }
    .reasoning { font-size: 13px; color: var(--muted); margin-bottom: 10px; }
    textarea {
      width: 100%;
      min-height: 96px;
      padding: 12px;
      border-radius: 12px;
      border: 1px solid var(--border);
      font-family: inherit;
      font-size: 14px;
      margin-bottom: 12px;
      resize: vertical;
    }
    .actions { display: flex; gap: 10px; flex-wrap: wrap; }
    button {
      padding: 9px 16px;
      border-radius: 10px;
      border: 1px solid var(--border);
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      background: var(--surface);
      color: var(--ink);
    }
    button.primary { background: var(--accent); color: #fff; border-color: var(--accent); }
    button.danger { color: var(--red); border-color: #FECACA; background: #FEF2F2; }
    .empty {
      background: var(--surface);
      border: 1px dashed var(--border);
      border-radius: 18px;
      padding: 40px;
      text-align: center;
      color: var(--muted);
    }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>Omnichannel AI SDR Console</h1>
        <div class="subtitle">Human-in-the-loop reply triage across Email, LinkedIn, and WhatsApp</div>
      </div>
      <button onclick="loadConsole()">Refresh Queue</button>
    </header>
    <div id="stats" class="stats-grid"></div>
    <div id="queue" class="queue-list"></div>
  </div>
  <script>
    function esc(s) {
      return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    }
    async function loadConsole() {
      const [statsRes, queueRes] = await Promise.all([fetch('/api/stats'), fetch('/api/queue')]);
      const stats = await statsRes.json();
      const queue = await queueRes.json();
      const stageEntries = Object.entries(stats.pipeline || {});
      document.getElementById('stats').innerHTML = `
        <div class="stat-card"><div class="stat-val">${queue.length}</div><div class="stat-lbl">Action Required</div></div>
        <div class="stat-card"><div class="stat-val">${stats.total_leads || 0}</div><div class="stat-lbl">Unified Leads</div></div>
        <div class="stat-card"><div class="stat-val">${stats.dnc_leads || 0}</div><div class="stat-lbl">Global DNC</div></div>
        <div class="stat-card"><div class="stat-val">${stageEntries.map(([k,v]) => k+': '+v).join(' · ') || 'None'}</div><div class="stat-lbl">Pipeline Breakdown</div></div>
      `;
      if (!queue.length) {
        document.getElementById('queue').innerHTML = '<div class="empty">Action Required queue is clear.</div>';
        return;
      }
      document.getElementById('queue').innerHTML = queue.map(item => `
        <div class="draft-card" id="card-${esc(item.draft_id)}">
          <div class="card-head">
            <div>
              <div class="lead-name">${esc(item.lead.full_name)} <span class="lead-meta">(${esc(item.lead.title)} @ ${esc(item.lead.company)})</span></div>
              <div class="lead-meta">${esc(item.lead.email || '')} · ${esc(item.lead.linkedin_url || '')} · ${esc(item.lead.whatsapp_number || '')}</div>
            </div>
            <div class="badges">
              <span class="badge">${esc(item.channel.toUpperCase())}</span>
              <span class="badge badge-intent">${esc(item.intent)} (${Math.round(item.confidence * 100)}%)</span>
            </div>
          </div>
          <div class="thread">
            ${(item.thread || []).map(m => `
              <div class="msg">
                <div class="msg-meta">[${esc(m.channel.toUpperCase())} · ${esc(m.direction.toUpperCase())}]</div>
                <div>${esc(m.body)}</div>
              </div>
            `).join('')}
          </div>
          <div class="reasoning"><strong>AI Triage:</strong> ${esc(item.reasoning)}</div>
          <textarea id="reply-${esc(item.draft_id)}">${esc(item.proposed_reply)}</textarea>
          <div class="actions">
            <button class="primary" onclick="approve('${esc(item.draft_id)}')">Approve &amp; Send</button>
            <button onclick="reject('${esc(item.draft_id)}')">Snooze Lead</button>
            <button class="danger" onclick="markDnc('${esc(item.lead.lead_id)}')">Mark Global DNC</button>
          </div>
        </div>
      `).join('');
    }
    async function approve(id) {
      const body = document.getElementById('reply-' + id).value;
      const res = await fetch('/api/queue/' + encodeURIComponent(id) + '/approve', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({reply: body})
      });
      if (!res.ok) alert(await res.text());
      await loadConsole();
    }
    async function reject(id) {
      await fetch('/api/queue/' + encodeURIComponent(id) + '/reject', { method: 'POST', body: '{}' });
      await loadConsole();
    }
    async function markDnc(leadId) {
      await fetch('/api/leads/' + encodeURIComponent(leadId) + '/dnc', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({reason: 'Operator manual DNC'})
      });
      await loadConsole();
    }
    loadConsole();
  </script>
</body>
</html>
"""


def build_http_server(
    engine: OmnichannelSDREngine,
    host: str = "127.0.0.1",
    port: int = 8787,
    webhook_secret: Optional[str] = None,
) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer bound to the given engine."""
    secret = webhook_secret if webhook_secret is not None else os.environ.get("SDR_WEBHOOK_SECRET", "")

    class SDRRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, status: int, html_text: str) -> None:
            raw = html_text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_body_bytes(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or "0")
            return self.rfile.read(length) if length > 0 else b""

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path

            if path == "/":
                self._send_html(HTTPStatus.OK, OPERATOR_CONSOLE_HTML)
                return

            if path == "/health":
                self._send_json(HTTPStatus.OK, {"status": "ok"})
                return

            if path == "/api/stats":
                leads = engine.store.list_leads()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "total_leads": len(leads),
                        "dnc_leads": sum(1 for l in leads if l.dnc),
                        "bounced_leads": sum(1 for l in leads if l.email_bounced),
                        "pending_queue": len(engine.store.list_pending_drafts()),
                        "pipeline": engine.store.pipeline_summary(),
                    },
                )
                return

            if path == "/api/queue":
                items = []
                for draft in engine.store.list_pending_drafts():
                    lead = engine.store.get_lead(draft.lead_id)
                    thread = engine.store.list_thread(draft.lead_id)
                    items.append(
                        {
                            "draft_id": draft.draft_id,
                            "channel": draft.channel.value,
                            "intent": draft.intent.value,
                            "confidence": draft.confidence,
                            "reasoning": draft.reasoning,
                            "proposed_reply": draft.proposed_reply,
                            "lead": {
                                "lead_id": lead.lead_id,
                                "full_name": lead.full_name,
                                "email": lead.email,
                                "linkedin_url": lead.linkedin_url,
                                "whatsapp_number": lead.whatsapp_number,
                                "company": lead.company,
                                "title": lead.title,
                            }
                            if lead
                            else {},
                            "thread": [
                                {
                                    "channel": m.channel.value,
                                    "direction": m.direction,
                                    "body": m.body,
                                    "created_at": m.created_at,
                                }
                                for m in thread
                            ],
                        }
                    )
                self._send_json(HTTPStatus.OK, items)
                return

            if path.startswith("/api/leads/"):
                lead_id = path.split("/api/leads/", 1)[1].strip("/")
                lead = engine.store.get_lead(lead_id)
                if lead is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Lead not found"})
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "lead": {
                            "lead_id": lead.lead_id,
                            "full_name": lead.full_name,
                            "email": lead.email,
                            "linkedin_url": lead.linkedin_url,
                            "whatsapp_number": lead.whatsapp_number,
                            "company": lead.company,
                            "title": lead.title,
                            "stage": lead.stage.value,
                            "dnc": lead.dnc,
                            "email_bounced": lead.email_bounced,
                        },
                        "thread": [
                            {
                                "message_id": m.message_id,
                                "channel": m.channel.value,
                                "direction": m.direction,
                                "body": m.body,
                                "created_at": m.created_at,
                            }
                            for m in engine.store.list_thread(lead.lead_id)
                        ],
                        "audit_events": [
                            {
                                "event_type": e.event_type,
                                "actor": e.actor,
                                "details": e.details,
                                "created_at": e.created_at,
                            }
                            for e in engine.store.list_audit_events(lead.lead_id)
                        ],
                    },
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            raw_bytes = self._read_body_bytes()

            if path.startswith("/webhooks/"):
                if secret:
                    sig = self.headers.get("X-Hub-Signature-256") or self.headers.get("X-SDR-Signature")
                    if not verify_hmac_sha256(secret, raw_bytes, sig):
                        self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid webhook signature"})
                        return

                provider = path.split("/webhooks/", 1)[1].strip("/")
                try:
                    payload = json.loads(raw_bytes.decode("utf-8") or "{}")
                    event = parse_provider_webhook(provider, payload)
                except (json.JSONDecodeError, ValueError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return

                lead = engine.store.find_lead_by_handle(
                    email=event.sender_email,
                    linkedin_url=event.sender_linkedin_url,
                    whatsapp_number=event.sender_whatsapp,
                )
                if lead is None:
                    lead = engine.register_lead(
                        full_name=event.sender_name or "Inbound Contact",
                        email=event.sender_email,
                        linkedin_url=event.sender_linkedin_url,
                        whatsapp_number=event.sender_whatsapp,
                    )

                idem_key = f"webhook:{event.provider}:{event.event_id}"
                if event.event_kind == "bounce":
                    updated = engine.ingest_bounce(
                        lead.lead_id,
                        reason=event.body,
                        provider=event.provider,
                        idempotency_key=idem_key,
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {"status": "bounce_recorded", "lead_id": updated.lead_id, "email_bounced": updated.email_bounced},
                    )
                    return

                draft = engine.ingest_reply(
                    lead.lead_id,
                    event.channel,
                    body=event.body,
                    subject=event.subject,
                    idempotency_key=idem_key,
                    provider=event.provider,
                )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "triaged",
                        "lead_id": lead.lead_id,
                        "draft_id": draft.draft_id,
                        "intent": draft.intent.value,
                        "draft_status": draft.status.value,
                    },
                )
                return

            try:
                body_json = json.loads(raw_bytes.decode("utf-8") or "{}")
            except json.JSONDecodeError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body"})
                return

            if path.startswith("/api/queue/") and path.endswith("/approve"):
                draft_id = path[len("/api/queue/") : -len("/approve")].strip("/")
                try:
                    sent = engine.approve_draft(draft_id, edited_reply=body_json.get("reply"))
                    self._send_json(HTTPStatus.OK, {"status": "sent", "message_id": sent.message_id})
                except KeyError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                except GuardrailViolation as exc:
                    self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return

            if path.startswith("/api/queue/") and path.endswith("/reject"):
                draft_id = path[len("/api/queue/") : -len("/reject")].strip("/")
                try:
                    resolved = engine.reject_draft(draft_id, snooze_lead=bool(body_json.get("snooze", True)))
                    self._send_json(HTTPStatus.OK, {"status": resolved.status.value})
                except KeyError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                return

            if path.startswith("/api/leads/") and path.endswith("/dnc"):
                lead_id = path[len("/api/leads/") : -len("/dnc")].strip("/")
                try:
                    lead = engine.mark_lead_dnc(lead_id, reason=str(body_json.get("reason") or "Operator DNC"))
                    self._send_json(HTTPStatus.OK, {"lead_id": lead.lead_id, "dnc": lead.dnc})
                except KeyError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    return ThreadingHTTPServer((host, port), SDRRequestHandler)
