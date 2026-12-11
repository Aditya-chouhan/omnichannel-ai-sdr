"""Core domain models for the Omnichannel AI SDR engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Channel(str, Enum):
    EMAIL = "email"
    LINKEDIN = "linkedin"
    WHATSAPP = "whatsapp"


class ReplyIntent(str, Enum):
    INTERESTED = "interested"
    MEETING_REQUESTED = "meeting_requested"
    OBJECTION = "objection"
    NOT_NOW = "not_now"
    OUT_OF_OFFICE = "out_of_office"
    UNSUBSCRIBE = "unsubscribe"
    UNCLEAR = "unclear"


class PipelineStage(str, Enum):
    NEW = "new"
    CONTACTED = "contacted"
    ACTION_REQUIRED = "action_required"
    WAITING_ON_PROSPECT = "waiting_on_prospect"
    MEETING_BOOKED = "meeting_booked"
    SNOOZED = "snoozed"
    EXHAUSTED = "exhausted"
    DO_NOT_CONTACT = "do_not_contact"


class DraftStatus(str, Enum):
    PENDING_APPROVAL = "pending_approval"
    APPROVED_SENT = "approved_sent"
    REJECTED = "rejected"
    AUTO_BLOCKED = "auto_blocked"


@dataclass(frozen=True)
class ChannelPolicy:
    """Per-channel sending caps and business-hour guardrails."""

    channel: Channel
    daily_limit: int
    start_hour_utc: int = 8
    end_hour_utc: int = 20

    def allows_hour(self, hour_utc: int) -> bool:
        return self.start_hour_utc <= hour_utc < self.end_hour_utc


@dataclass
class Lead:
    """Unified person + company record across all outreach channels."""

    lead_id: str
    full_name: str
    email: Optional[str] = None
    linkedin_url: Optional[str] = None
    whatsapp_number: Optional[str] = None
    company: str = ""
    title: str = ""
    stage: PipelineStage = PipelineStage.NEW
    dnc: bool = False
    dnc_reason: Optional[str] = None
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)


@dataclass
class Message:
    """Single inbound or outbound touchpoint normalized across channels."""

    message_id: str
    lead_id: str
    channel: Channel
    direction: str  # "outbound" | "inbound"
    body: str
    subject: Optional[str] = None
    created_at: str = field(default_factory=utc_now_iso)


@dataclass
class DraftAction:
    """AI-classified reply paired with a human-approvable response draft."""

    draft_id: str
    lead_id: str
    inbound_message_id: str
    channel: Channel
    intent: ReplyIntent
    confidence: float
    reasoning: str
    proposed_reply: str
    status: DraftStatus = DraftStatus.PENDING_APPROVAL
    created_at: str = field(default_factory=utc_now_iso)
    resolved_at: Optional[str] = None
