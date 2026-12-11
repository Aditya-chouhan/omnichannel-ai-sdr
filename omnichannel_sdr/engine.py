"""Orchestration engine for multi-channel outbound, reply triage, and human-in-the-loop approval."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Callable, Optional

from .classifier import ReplyClassifier
from .models import (
    Channel,
    ChannelPolicy,
    DraftAction,
    DraftStatus,
    Lead,
    Message,
    PipelineStage,
    ReplyIntent,
)
from .store import SDRStore


class GuardrailViolation(RuntimeError):
    """Raised when an outbound send violates DNC, sending window, or daily cap rules."""


DEFAULT_POLICIES: dict[Channel, ChannelPolicy] = {
    Channel.EMAIL: ChannelPolicy(channel=Channel.EMAIL, daily_limit=50, start_hour_utc=7, end_hour_utc=21),
    Channel.LINKEDIN: ChannelPolicy(channel=Channel.LINKEDIN, daily_limit=25, start_hour_utc=6, end_hour_utc=22),
    Channel.WHATSAPP: ChannelPolicy(channel=Channel.WHATSAPP, daily_limit=40, start_hour_utc=8, end_hour_utc=20),
}


class OmnichannelSDREngine:
    """Coordinates unified lead records, guarded outbound sends, and AI reply triage."""

    def __init__(
        self,
        store: Optional[SDRStore] = None,
        classifier: Optional[ReplyClassifier] = None,
        policies: Optional[dict[Channel, ChannelPolicy]] = None,
        transport_fn: Optional[Callable[[Lead, Channel, str, Optional[str]], None]] = None,
    ) -> None:
        self.store = store or SDRStore()
        self.classifier = classifier or ReplyClassifier()
        self.policies = policies or dict(DEFAULT_POLICIES)
        self.transport_fn = transport_fn

    def register_lead(
        self,
        full_name: str,
        email: Optional[str] = None,
        linkedin_url: Optional[str] = None,
        whatsapp_number: Optional[str] = None,
        company: str = "",
        title: str = "",
        lead_id: Optional[str] = None,
    ) -> Lead:
        existing = self.store.find_lead_by_handle(
            email=email,
            linkedin_url=linkedin_url,
            whatsapp_number=whatsapp_number,
        )
        if existing:
            return existing

        lead = Lead(
            lead_id=lead_id or f"lead_{uuid.uuid4().hex[:10]}",
            full_name=full_name,
            email=email,
            linkedin_url=linkedin_url,
            whatsapp_number=whatsapp_number,
            company=company,
            title=title,
        )
        return self.store.upsert_lead(lead)

    def send_outbound(
        self,
        lead_id: str,
        channel: Channel,
        body: str,
        subject: Optional[str] = None,
        now_utc: Optional[datetime] = None,
    ) -> Message:
        lead = self._require_lead(lead_id)
        now = now_utc or datetime.now(timezone.utc)
        self._assert_send_allowed(lead, channel, now)

        if self.transport_fn is not None:
            self.transport_fn(lead, channel, body, subject)

        msg = Message(
            message_id=f"msg_{uuid.uuid4().hex[:10]}",
            lead_id=lead.lead_id,
            channel=channel,
            direction="outbound",
            subject=subject,
            body=body,
        )
        self.store.add_message(msg)
        self.store.record_send(channel, lead.lead_id, now.date().isoformat())

        if lead.stage == PipelineStage.NEW:
            self.store.set_lead_stage(lead.lead_id, PipelineStage.CONTACTED)
        elif lead.stage == PipelineStage.ACTION_REQUIRED:
            self.store.set_lead_stage(lead.lead_id, PipelineStage.WAITING_ON_PROSPECT)

        return msg

    def ingest_reply(
        self,
        lead_id: str,
        channel: Channel,
        body: str,
        subject: Optional[str] = None,
    ) -> DraftAction:
        lead = self._require_lead(lead_id)

        inbound = Message(
            message_id=f"msg_{uuid.uuid4().hex[:10]}",
            lead_id=lead.lead_id,
            channel=channel,
            direction="inbound",
            subject=subject,
            body=body,
        )
        self.store.add_message(inbound)

        triage = self.classifier.classify_and_draft(lead, channel, body)

        if triage.intent == ReplyIntent.UNSUBSCRIBE:
            self.store.mark_dnc(lead.lead_id, reason=f"Auto-DNC on {channel.value} reply")
            draft = DraftAction(
                draft_id=f"draft_{uuid.uuid4().hex[:10]}",
                lead_id=lead.lead_id,
                inbound_message_id=inbound.message_id,
                channel=channel,
                intent=triage.intent,
                confidence=triage.confidence,
                reasoning=triage.reasoning,
                proposed_reply="",
                status=DraftStatus.AUTO_BLOCKED,
            )
            self.store.add_draft(draft)
            return draft

        self.store.set_lead_stage(lead.lead_id, PipelineStage.ACTION_REQUIRED)
        draft = DraftAction(
            draft_id=f"draft_{uuid.uuid4().hex[:10]}",
            lead_id=lead.lead_id,
            inbound_message_id=inbound.message_id,
            channel=channel,
            intent=triage.intent,
            confidence=triage.confidence,
            reasoning=triage.reasoning,
            proposed_reply=triage.proposed_reply,
            status=DraftStatus.PENDING_APPROVAL,
        )
        self.store.add_draft(draft)
        return draft

    def approve_draft(
        self,
        draft_id: str,
        edited_reply: Optional[str] = None,
        now_utc: Optional[datetime] = None,
    ) -> Message:
        draft = self.store.get_draft(draft_id)
        if draft is None:
            raise KeyError(f"Draft not found: {draft_id}")
        if draft.status != DraftStatus.PENDING_APPROVAL:
            raise GuardrailViolation(f"Draft {draft_id} is not pending approval (status={draft.status.value}).")

        reply_text = edited_reply if edited_reply is not None else draft.proposed_reply
        if not reply_text.strip():
            raise GuardrailViolation("Cannot approve an empty reply.")

        sent_msg = self.send_outbound(
            lead_id=draft.lead_id,
            channel=draft.channel,
            body=reply_text,
            now_utc=now_utc,
        )
        self.store.resolve_draft(draft_id, DraftStatus.APPROVED_SENT, final_reply=reply_text)

        next_stage = (
            PipelineStage.MEETING_BOOKED
            if draft.intent == ReplyIntent.MEETING_REQUESTED
            else PipelineStage.WAITING_ON_PROSPECT
        )
        self.store.set_lead_stage(draft.lead_id, next_stage)
        return sent_msg

    def reject_draft(self, draft_id: str, snooze_lead: bool = True) -> DraftAction:
        draft = self.store.get_draft(draft_id)
        if draft is None:
            raise KeyError(f"Draft not found: {draft_id}")
        resolved = self.store.resolve_draft(draft_id, DraftStatus.REJECTED)
        if snooze_lead:
            self.store.set_lead_stage(draft.lead_id, PipelineStage.SNOOZED)
        return resolved

    def _require_lead(self, lead_id: str) -> Lead:
        lead = self.store.get_lead(lead_id)
        if lead is None:
            raise KeyError(f"Lead not found: {lead_id}")
        return lead

    def _assert_send_allowed(self, lead: Lead, channel: Channel, now_utc: datetime) -> None:
        if lead.dnc or lead.stage == PipelineStage.DO_NOT_CONTACT:
            raise GuardrailViolation(f"Lead {lead.lead_id} is marked Do Not Contact across all channels.")

        policy = self.policies.get(channel)
        if policy is None:
            return

        if not policy.allows_hour(now_utc.hour):
            raise GuardrailViolation(
                f"Channel {channel.value} outside sending window ({policy.start_hour_utc:02d}:00-{policy.end_hour_utc:02d}:00 UTC)."
            )

        sent_today = self.store.count_sends_on_date(channel, now_utc.date().isoformat())
        if sent_today >= policy.daily_limit:
            raise GuardrailViolation(
                f"Daily send cap reached for {channel.value} ({sent_today}/{policy.daily_limit})."
            )
