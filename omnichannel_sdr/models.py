"""Core domain models for the Omnichannel AI SDR engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


FREEMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "ymail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "icloud.com",
        "me.com",
        "proton.me",
        "protonmail.com",
        "aol.com",
    }
)


def extract_corporate_domain(email: Optional[str]) -> Optional[str]:
    """Extract lowercase corporate domain from email, returning None for freemail."""
    if not email or "@" not in email:
        return None
    domain = email.rsplit("@", 1)[1].strip().lower()
    if not domain or domain in FREEMAIL_DOMAINS:
        return None
    return domain


class Channel(str, Enum):
    EMAIL = "email"
    LINKEDIN = "linkedin"
    WHATSAPP = "whatsapp"


class ReplyIntent(str, Enum):
    INTERESTED = "interested"
    MEETING_REQUESTED = "meeting_requested"
    REFERRAL = "referral"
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


class EnrollmentStatus(str, Enum):
    ACTIVE = "active"
    PAUSED_ON_REPLY = "paused_on_reply"
    COMPLETED = "completed"
    STOPPED_DNC = "stopped_dnc"


@dataclass(frozen=True)
class ChannelPolicy:
    """Per-channel sending caps, corporate domain cooling, and business-hour guardrails."""

    channel: Channel
    daily_limit: int
    start_hour_utc: int = 8
    end_hour_utc: int = 20
    max_daily_per_domain: int = 2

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
    email_bounced: bool = False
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
    provider: Optional[str] = None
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


@dataclass(frozen=True)
class SequenceStep:
    """A single step in a multi-channel outbound sequence."""

    step_index: int
    channel: Channel
    delay_hours: int
    body_template: str
    subject_template: Optional[str] = None


@dataclass
class Sequence:
    """Named multi-channel sequence definition."""

    sequence_id: str
    name: str
    steps: list[SequenceStep]
    created_at: str = field(default_factory=utc_now_iso)


@dataclass
class SequenceEnrollment:
    """Tracks a lead's live progression through a multi-channel sequence."""

    enrollment_id: str
    sequence_id: str
    lead_id: str
    current_step: int = 0
    status: EnrollmentStatus = EnrollmentStatus.ACTIVE
    next_run_at: str = field(default_factory=utc_now_iso)
    pause_reason: Optional[str] = None
    updated_at: str = field(default_factory=utc_now_iso)


@dataclass
class AuditEvent:
    """Immutable chronological audit trail record."""

    event_id: str
    lead_id: Optional[str]
    event_type: str
    actor: str
    details: dict
    created_at: str = field(default_factory=utc_now_iso)
