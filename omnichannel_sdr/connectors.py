"""Native webhook parsers and pluggable outbound transports across GTM providers."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional

from .models import Channel, Lead


@dataclass(frozen=True)
class NormalizedWebhookEvent:
    """Canonical inbound event extracted from any supported provider payload."""

    provider: str
    event_kind: str  # "reply" | "bounce"
    channel: Channel
    event_id: str
    sender_email: Optional[str] = None
    sender_linkedin_url: Optional[str] = None
    sender_whatsapp: Optional[str] = None
    sender_name: Optional[str] = None
    subject: Optional[str] = None
    body: str = ""


def verify_hmac_sha256(secret: str, payload_bytes: bytes, signature_header: Optional[str]) -> bool:
    """Verify HMAC-SHA256 webhook signature (supports optional 'sha256=' prefix)."""
    if not secret:
        return True
    if not signature_header:
        return False
    expected = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    provided = signature_header.strip()
    if provided.startswith("sha256="):
        provided = provided[len("sha256=") :]
    return hmac.compare_digest(expected, provided)


def parse_resend_webhook(payload: dict[str, Any]) -> NormalizedWebhookEvent:
    event_type = str(payload.get("type", "email.received"))
    data = payload.get("data", payload)
    event_id = str(payload.get("id") or data.get("email_id") or data.get("id") or "")
    sender = data.get("from") or data.get("to")
    if isinstance(sender, list):
        sender = sender[0] if sender else None

    if "bounce" in event_type.lower():
        return NormalizedWebhookEvent(
            provider="resend",
            event_kind="bounce",
            channel=Channel.EMAIL,
            event_id=event_id or f"resend_bounce_{sender}",
            sender_email=str(sender) if sender else None,
            body=str(data.get("reason") or "Hard email bounce reported by Resend."),
        )

    return NormalizedWebhookEvent(
        provider="resend",
        event_kind="reply",
        channel=Channel.EMAIL,
        event_id=event_id or f"resend_reply_{sender}",
        sender_email=str(sender) if sender else None,
        subject=data.get("subject"),
        body=str(data.get("text") or data.get("html") or data.get("body") or ""),
    )


def parse_smartlead_webhook(payload: dict[str, Any]) -> NormalizedWebhookEvent:
    event_type = str(payload.get("event_type") or payload.get("type") or "EMAIL_REPLY").upper()
    lead_email = payload.get("to_email") or payload.get("lead_email") or payload.get("email")
    event_id = str(payload.get("event_id") or payload.get("sl_email_lead_id") or f"sl_{lead_email}_{event_type}")

    if "BOUNCE" in event_type:
        return NormalizedWebhookEvent(
            provider="smartlead",
            event_kind="bounce",
            channel=Channel.EMAIL,
            event_id=event_id,
            sender_email=str(lead_email) if lead_email else None,
            body=str(payload.get("bounce_reason") or "Hard bounce reported by Smartlead."),
        )

    return NormalizedWebhookEvent(
        provider="smartlead",
        event_kind="reply",
        channel=Channel.EMAIL,
        event_id=event_id,
        sender_email=str(lead_email) if lead_email else None,
        sender_name=payload.get("lead_name"),
        subject=payload.get("subject"),
        body=str(payload.get("reply_text") or payload.get("preview_text") or payload.get("body") or ""),
    )


def parse_instantly_webhook(payload: dict[str, Any]) -> NormalizedWebhookEvent:
    event_type = str(payload.get("event_type") or "reply_received").lower()
    lead_email = payload.get("lead_email") or payload.get("email")
    event_id = str(payload.get("id") or payload.get("timestamp") or f"inst_{lead_email}_{event_type}")

    if "bounce" in event_type:
        return NormalizedWebhookEvent(
            provider="instantly",
            event_kind="bounce",
            channel=Channel.EMAIL,
            event_id=event_id,
            sender_email=str(lead_email) if lead_email else None,
            body=str(payload.get("reason") or "Hard bounce reported by Instantly."),
        )

    return NormalizedWebhookEvent(
        provider="instantly",
        event_kind="reply",
        channel=Channel.EMAIL,
        event_id=event_id,
        sender_email=str(lead_email) if lead_email else None,
        subject=payload.get("email_subject") or payload.get("subject"),
        body=str(payload.get("reply_text") or payload.get("text") or payload.get("body") or ""),
    )


def parse_unipile_webhook(payload: dict[str, Any]) -> NormalizedWebhookEvent:
    sender = payload.get("sender") or {}
    linkedin_url = (
        sender.get("public_profile_url")
        or payload.get("linkedin_url")
        or sender.get("attendee_provider_id")
    )
    event_id = str(payload.get("message_id") or payload.get("id") or f"unipile_{linkedin_url}")
    return NormalizedWebhookEvent(
        provider="unipile",
        event_kind="reply",
        channel=Channel.LINKEDIN,
        event_id=event_id,
        sender_linkedin_url=linkedin_url,
        sender_name=sender.get("name") or payload.get("sender_name"),
        body=str(payload.get("message") or payload.get("text") or payload.get("body") or ""),
    )


def parse_heyreach_webhook(payload: dict[str, Any]) -> NormalizedWebhookEvent:
    lead = payload.get("lead") or {}
    linkedin_url = lead.get("linkedinUrl") or payload.get("linkedin_url")
    event_id = str(payload.get("eventId") or payload.get("messageId") or f"heyreach_{linkedin_url}")
    return NormalizedWebhookEvent(
        provider="heyreach",
        event_kind="reply",
        channel=Channel.LINKEDIN,
        event_id=event_id,
        sender_linkedin_url=linkedin_url,
        sender_email=lead.get("emailAddress"),
        sender_name=f"{lead.get('firstName', '')} {lead.get('lastName', '')}".strip() or None,
        body=str(payload.get("messageText") or payload.get("text") or payload.get("body") or ""),
    )


def parse_whatsapp_webhook(payload: dict[str, Any]) -> NormalizedWebhookEvent:
    if "entry" in payload:
        value = payload["entry"][0]["changes"][0]["value"]
        msg = value["messages"][0]
        contacts = value.get("contacts") or [{}]
        wa_from = str(msg.get("from", ""))
        if wa_from and not wa_from.startswith("+"):
            wa_from = f"+{wa_from}"
        return NormalizedWebhookEvent(
            provider="whatsapp_cloud",
            event_kind="reply",
            channel=Channel.WHATSAPP,
            event_id=str(msg.get("id") or f"wa_{wa_from}"),
            sender_whatsapp=wa_from,
            sender_name=(contacts[0].get("profile") or {}).get("name"),
            body=str((msg.get("text") or {}).get("body") or ""),
        )

    wa_from = str(payload.get("from") or payload.get("whatsapp_number") or "")
    return NormalizedWebhookEvent(
        provider="whatsapp",
        event_kind="reply",
        channel=Channel.WHATSAPP,
        event_id=str(payload.get("message_id") or f"wa_{wa_from}"),
        sender_whatsapp=wa_from or None,
        sender_name=payload.get("name"),
        body=str(payload.get("body") or payload.get("text") or ""),
    )


def parse_provider_webhook(provider: str, payload: dict[str, Any]) -> NormalizedWebhookEvent:
    """Normalize inbound webhook JSON from any supported GTM provider."""
    key = provider.strip().lower()
    if key == "resend":
        return parse_resend_webhook(payload)
    if key == "smartlead":
        return parse_smartlead_webhook(payload)
    if key == "instantly":
        return parse_instantly_webhook(payload)
    if key in ("unipile", "linkedin"):
        if "lead" in payload and "messageText" in payload:
            return parse_heyreach_webhook(payload)
        return parse_unipile_webhook(payload)
    if key == "heyreach":
        return parse_heyreach_webhook(payload)
    if key == "whatsapp":
        return parse_whatsapp_webhook(payload)
    if key == "email":
        if "sl_email_lead_id" in payload or "event_type" in payload and "EMAIL_" in str(payload.get("event_type")):
            return parse_smartlead_webhook(payload)
        if "type" in payload and "data" in payload:
            return parse_resend_webhook(payload)
        return NormalizedWebhookEvent(
            provider="email",
            event_kind="reply",
            channel=Channel.EMAIL,
            event_id=str(payload.get("event_id") or payload.get("message_id") or f"email_{payload.get('email')}"),
            sender_email=payload.get("email") or payload.get("from"),
            sender_name=payload.get("name"),
            subject=payload.get("subject"),
            body=str(payload.get("body") or payload.get("text") or ""),
        )
    raise ValueError(f"Unsupported webhook provider: {provider}")


class DryRunTransport:
    """Safe in-memory transport recording outbound dispatches without network calls."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    def __call__(self, lead: Lead, channel: Channel, body: str, subject: Optional[str]) -> None:
        self.sent.append(
            {
                "lead_id": lead.lead_id,
                "channel": channel.value,
                "to": lead.email or lead.linkedin_url or lead.whatsapp_number,
                "subject": subject,
                "body": body,
            }
        )


class WebhookTransport:
    """Forwards approved outbound sends as JSON POSTs to an orchestration endpoint (e.g. n8n)."""

    def __init__(self, webhook_url: str, timeout_sec: float = 10.0) -> None:
        self.webhook_url = webhook_url
        self.timeout_sec = timeout_sec

    def __call__(self, lead: Lead, channel: Channel, body: str, subject: Optional[str]) -> None:
        payload = {
            "lead_id": lead.lead_id,
            "full_name": lead.full_name,
            "channel": channel.value,
            "email": lead.email,
            "linkedin_url": lead.linkedin_url,
            "whatsapp_number": lead.whatsapp_number,
            "subject": subject,
            "body": body,
        }
        req = urllib.request.Request(
            self.webhook_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec):
            return


class ResendEmailTransport:
    """Sends live email via Resend REST API when RESEND_API_KEY is configured."""

    def __init__(self, api_key: Optional[str] = None, from_address: Optional[str] = None) -> None:
        self.api_key = api_key or os.environ.get("RESEND_API_KEY")
        self.from_address = from_address or os.environ.get("RESEND_FROM", "sdr@example.com")

    def __call__(self, lead: Lead, channel: Channel, body: str, subject: Optional[str]) -> None:
        if channel != Channel.EMAIL or not self.api_key or not lead.email:
            return
        payload = {
            "from": self.from_address,
            "to": [lead.email],
            "subject": subject or "Re: Following up",
            "text": body,
        }
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10.0):
            return
