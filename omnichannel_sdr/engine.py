"""Orchestration engine for multi-channel sequences, reply triage, and safety guardrails."""

from __future__ import annotations

import csv
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from .classifier import ReplyClassifier
from .models import (
    AuditEvent,
    Channel,
    ChannelPolicy,
    DraftAction,
    DraftStatus,
    EnrollmentStatus,
    Lead,
    Message,
    PipelineStage,
    ReplyIntent,
    Sequence,
    SequenceEnrollment,
    SequenceStep,
    extract_corporate_domain,
)
from .store import SDRStore


class GuardrailViolation(RuntimeError):
    """Raised when an outbound send violates DNC, bounce, window, domain, or cap rules."""


_UNRESOLVED_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\{\{[^}]+\}\}"),
    re.compile(r"\[INSERT[^\]]*\]", re.IGNORECASE),
    re.compile(r"<(?:COMPANY|FIRST_NAME|NAME|ROLE|TITLE)>"),
    re.compile(r"\bTODO\b"),
)


def validate_outbound_text(text: str, subject: Optional[str] = None) -> None:
    """Fail-closed check blocking unresolved merge tokens or placeholder strings."""
    for field_name, value in (("body", text), ("subject", subject or "")):
        for pattern in _UNRESOLVED_TOKEN_PATTERNS:
            match = pattern.search(value)
            if match:
                raise GuardrailViolation(
                    f"Unresolved template placeholder '{match.group(0)}' in {field_name}."
                )


def render_template(template: str, lead: Lead) -> str:
    """Safely render lead merge fields into a sequence template."""
    first_name = (lead.full_name.split()[0] if lead.full_name else "there").strip()
    replacements = {
        "{{first_name}}": first_name,
        "{{full_name}}": lead.full_name or first_name,
        "{{company}}": lead.company or "your team",
        "{{title}}": lead.title or "your role",
    }
    rendered = template
    for token, value in replacements.items():
        rendered = rendered.replace(token, value)
    return rendered


DEFAULT_POLICIES: dict[Channel, ChannelPolicy] = {
    Channel.EMAIL: ChannelPolicy(
        channel=Channel.EMAIL, daily_limit=50, start_hour_utc=7, end_hour_utc=21, max_daily_per_domain=2
    ),
    Channel.LINKEDIN: ChannelPolicy(
        channel=Channel.LINKEDIN, daily_limit=25, start_hour_utc=6, end_hour_utc=22, max_daily_per_domain=3
    ),
    Channel.WHATSAPP: ChannelPolicy(
        channel=Channel.WHATSAPP, daily_limit=40, start_hour_utc=8, end_hour_utc=20, max_daily_per_domain=2
    ),
}


class OmnichannelSDREngine:
    """Coordinates unified lead records, guarded outbound sequences, and AI reply triage."""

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
        saved = self.store.upsert_lead(lead)
        self._audit(
            saved.lead_id,
            "LEAD_REGISTERED",
            "system",
            {"company": saved.company, "email": saved.email, "linkedin": saved.linkedin_url},
        )
        return saved

    def bulk_import_leads(
        self,
        path: str | Path,
        sequence_id: Optional[str] = None,
        start_at: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Import leads from CSV or JSONL with automatic deduplication and optional sequence enrollment."""
        src = Path(path)
        rows: list[dict[str, Any]] = []
        if src.suffix.lower() == ".jsonl":
            for line in src.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rows.append(json.loads(line))
        elif src.suffix.lower() == ".csv":
            with src.open("r", encoding="utf-8", newline="") as f:
                rows.extend(csv.DictReader(f))
        else:
            raise ValueError(f"Unsupported lead import format: {src.suffix}")

        imported_ids: list[str] = []
        for row in rows:
            lead = self.register_lead(
                full_name=(row.get("full_name") or row.get("name") or "Unknown").strip(),
                email=(row.get("email") or "").strip() or None,
                linkedin_url=(row.get("linkedin_url") or "").strip() or None,
                whatsapp_number=(row.get("whatsapp_number") or "").strip() or None,
                company=(row.get("company") or "").strip(),
                title=(row.get("title") or "").strip(),
            )
            imported_ids.append(lead.lead_id)
            if sequence_id:
                self.enroll_lead(sequence_id, lead.lead_id, start_at=start_at)

        return {"imported_count": len(imported_ids), "lead_ids": imported_ids}

    def create_sequence(self, name: str, steps: list[SequenceStep], sequence_id: Optional[str] = None) -> Sequence:
        seq = Sequence(
            sequence_id=sequence_id or f"seq_{uuid.uuid4().hex[:8]}",
            name=name,
            steps=sorted(steps, key=lambda s: s.step_index),
        )
        self.store.save_sequence(seq)
        return seq

    def enroll_lead(
        self,
        sequence_id: str,
        lead_id: str,
        start_at: Optional[datetime] = None,
    ) -> SequenceEnrollment:
        seq = self.store.get_sequence(sequence_id)
        if seq is None:
            raise KeyError(f"Sequence not found: {sequence_id}")
        lead = self._require_lead(lead_id)
        if lead.dnc:
            raise GuardrailViolation(f"Cannot enroll DNC lead {lead_id} into sequence.")

        run_at = (start_at or datetime.now(timezone.utc)).replace(microsecond=0).isoformat()
        enrollment = SequenceEnrollment(
            enrollment_id=f"enr_{uuid.uuid4().hex[:10]}",
            sequence_id=sequence_id,
            lead_id=lead_id,
            current_step=0,
            status=EnrollmentStatus.ACTIVE,
            next_run_at=run_at,
        )
        self.store.upsert_enrollment(enrollment)
        self._audit(lead_id, "SEQUENCE_ENROLLED", "system", {"sequence_id": sequence_id})
        return enrollment

    def advance_sequences(self, now_utc: Optional[datetime] = None) -> dict[str, Any]:
        """Execute all due sequence steps while honoring DNC, bounces, caps, and domain cooling."""
        now = (now_utc or datetime.now(timezone.utc)).replace(microsecond=0)
        due = self.store.list_due_enrollments(now.isoformat())
        sent_count = 0
        skipped: list[dict[str, str]] = []

        for enr in due:
            seq = self.store.get_sequence(enr.sequence_id)
            lead = self.store.get_lead(enr.lead_id)
            if seq is None or lead is None:
                continue

            if enr.current_step >= len(seq.steps):
                enr.status = EnrollmentStatus.COMPLETED
                enr.updated_at = now.isoformat()
                self.store.upsert_enrollment(enr)
                continue

            step = seq.steps[enr.current_step]
            body = render_template(step.body_template, lead)
            subject = render_template(step.subject_template, lead) if step.subject_template else None

            try:
                self.send_outbound(
                    lead_id=lead.lead_id,
                    channel=step.channel,
                    body=body,
                    subject=subject,
                    now_utc=now,
                    idempotency_key=f"seq:{enr.enrollment_id}:step:{step.step_index}",
                )
                sent_count += 1
                enr.current_step += 1
                if enr.current_step >= len(seq.steps):
                    enr.status = EnrollmentStatus.COMPLETED
                else:
                    next_step = seq.steps[enr.current_step]
                    enr.next_run_at = (now + timedelta(hours=next_step.delay_hours)).isoformat()
                enr.updated_at = now.isoformat()
                self.store.upsert_enrollment(enr)
            except GuardrailViolation as exc:
                skipped.append({"lead_id": lead.lead_id, "channel": step.channel.value, "reason": str(exc)})

        return {"due_count": len(due), "sent_count": sent_count, "skipped": skipped}

    def send_outbound(
        self,
        lead_id: str,
        channel: Channel,
        body: str,
        subject: Optional[str] = None,
        now_utc: Optional[datetime] = None,
        idempotency_key: Optional[str] = None,
        provider: Optional[str] = None,
    ) -> Message:
        if idempotency_key:
            cached = self.store.get_idempotency(idempotency_key)
            if cached is not None:
                return Message(
                    message_id=cached["message_id"],
                    lead_id=cached["lead_id"],
                    channel=Channel(cached["channel"]),
                    direction=cached["direction"],
                    body=cached["body"],
                    subject=cached.get("subject"),
                    provider=cached.get("provider"),
                    created_at=cached["created_at"],
                )

        lead = self._require_lead(lead_id)
        now = now_utc or datetime.now(timezone.utc)
        validate_outbound_text(body, subject)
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
            provider=provider,
        )
        self.store.add_message(msg)
        send_date = now.date().isoformat()
        self.store.record_send(channel, lead.lead_id, send_date)

        corp_domain = extract_corporate_domain(lead.email)
        if corp_domain:
            self.store.record_domain_send(corp_domain, lead.lead_id, send_date)

        if lead.stage == PipelineStage.NEW:
            self.store.set_lead_stage(lead.lead_id, PipelineStage.CONTACTED)
        elif lead.stage == PipelineStage.ACTION_REQUIRED:
            self.store.set_lead_stage(lead.lead_id, PipelineStage.WAITING_ON_PROSPECT)

        self._audit(
            lead.lead_id,
            "OUTBOUND_SENT",
            "engine",
            {"channel": channel.value, "message_id": msg.message_id, "provider": provider},
        )

        if idempotency_key:
            self.store.save_idempotency(
                idempotency_key,
                "send_outbound",
                {
                    "message_id": msg.message_id,
                    "lead_id": msg.lead_id,
                    "channel": msg.channel.value,
                    "direction": msg.direction,
                    "body": msg.body,
                    "subject": msg.subject,
                    "provider": msg.provider,
                    "created_at": msg.created_at,
                },
            )

        return msg

    def ingest_reply(
        self,
        lead_id: str,
        channel: Channel,
        body: str,
        subject: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        provider: Optional[str] = None,
    ) -> DraftAction:
        if idempotency_key:
            cached = self.store.get_idempotency(idempotency_key)
            if cached is not None:
                existing_draft = self.store.get_draft(cached["draft_id"])
                if existing_draft is not None:
                    return existing_draft

        lead = self._require_lead(lead_id)

        inbound = Message(
            message_id=f"msg_{uuid.uuid4().hex[:10]}",
            lead_id=lead.lead_id,
            channel=channel,
            direction="inbound",
            subject=subject,
            body=body,
            provider=provider,
        )
        self.store.add_message(inbound)

        # Critical GTM Invariant: any reply on any channel pauses active multi-channel sequences.
        paused_count = self.store.pause_active_enrollments(
            lead.lead_id, reason=f"Inbound reply on {channel.value}"
        )
        if paused_count > 0:
            self._audit(
                lead.lead_id,
                "SEQUENCE_PAUSED_ON_REPLY",
                "engine",
                {"channel": channel.value, "paused_enrollments": paused_count},
            )

        triage = self.classifier.classify_and_draft(lead, channel, body)

        if triage.intent == ReplyIntent.UNSUBSCRIBE:
            reason = f"Auto-DNC on {channel.value} reply"
            self.store.mark_dnc(lead.lead_id, reason=reason)
            self.store.stop_enrollments_dnc(lead.lead_id, reason=reason)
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
            self._audit(
                lead.lead_id,
                "DNC_TRIGGERED",
                "classifier",
                {"channel": channel.value, "draft_id": draft.draft_id},
            )
        else:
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
            self._audit(
                lead.lead_id,
                "REPLY_TRIAGED",
                "classifier",
                {
                    "channel": channel.value,
                    "intent": triage.intent.value,
                    "confidence": triage.confidence,
                    "draft_id": draft.draft_id,
                },
            )

        if idempotency_key:
            self.store.save_idempotency(idempotency_key, "ingest_reply", {"draft_id": draft.draft_id})

        return draft

    def ingest_bounce(
        self,
        lead_id: str,
        reason: str = "Hard email bounce",
        provider: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> Lead:
        if idempotency_key and self.store.get_idempotency(idempotency_key) is not None:
            return self._require_lead(lead_id)

        lead = self._require_lead(lead_id)
        self.store.mark_email_bounced(lead.lead_id)
        self._audit(
            lead.lead_id,
            "EMAIL_BOUNCED",
            provider or "webhook",
            {"reason": reason, "email": lead.email},
        )
        if idempotency_key:
            self.store.save_idempotency(idempotency_key, "ingest_bounce", {"lead_id": lead.lead_id})
        return self._require_lead(lead.lead_id)

    def mark_lead_dnc(self, lead_id: str, reason: str, actor: str = "operator") -> Lead:
        lead = self._require_lead(lead_id)
        self.store.mark_dnc(lead.lead_id, reason=reason)
        self.store.stop_enrollments_dnc(lead.lead_id, reason=reason)
        self._audit(lead.lead_id, "DNC_MANUAL", actor, {"reason": reason})
        return self._require_lead(lead.lead_id)

    def approve_draft(
        self,
        draft_id: str,
        edited_reply: Optional[str] = None,
        now_utc: Optional[datetime] = None,
        actor: str = "operator",
    ) -> Message:
        draft = self.store.get_draft(draft_id)
        if draft is None:
            raise KeyError(f"Draft not found: {draft_id}")
        if draft.status != DraftStatus.PENDING_APPROVAL:
            raise GuardrailViolation(
                f"Draft {draft_id} is not pending approval (status={draft.status.value})."
            )

        reply_text = edited_reply if edited_reply is not None else draft.proposed_reply
        if not reply_text.strip():
            raise GuardrailViolation("Cannot approve an empty reply.")

        sent_msg = self.send_outbound(
            lead_id=draft.lead_id,
            channel=draft.channel,
            body=reply_text,
            now_utc=now_utc,
            idempotency_key=f"approve:{draft_id}",
        )
        self.store.resolve_draft(draft_id, DraftStatus.APPROVED_SENT, final_reply=reply_text)

        next_stage = (
            PipelineStage.MEETING_BOOKED
            if draft.intent == ReplyIntent.MEETING_REQUESTED
            else PipelineStage.WAITING_ON_PROSPECT
        )
        self.store.set_lead_stage(draft.lead_id, next_stage)
        self._audit(
            draft.lead_id,
            "DRAFT_APPROVED",
            actor,
            {"draft_id": draft_id, "next_stage": next_stage.value},
        )
        return sent_msg

    def reject_draft(
        self, draft_id: str, snooze_lead: bool = True, actor: str = "operator"
    ) -> DraftAction:
        draft = self.store.get_draft(draft_id)
        if draft is None:
            raise KeyError(f"Draft not found: {draft_id}")
        resolved = self.store.resolve_draft(draft_id, DraftStatus.REJECTED)
        if snooze_lead:
            self.store.set_lead_stage(draft.lead_id, PipelineStage.SNOOZED)
        self._audit(
            draft.lead_id,
            "DRAFT_REJECTED",
            actor,
            {"draft_id": draft_id, "snoozed": snooze_lead},
        )
        return resolved

    def _require_lead(self, lead_id: str) -> Lead:
        lead = self.store.get_lead(lead_id)
        if lead is None:
            raise KeyError(f"Lead not found: {lead_id}")
        return lead

    def _assert_send_allowed(self, lead: Lead, channel: Channel, now_utc: datetime) -> None:
        if lead.dnc or lead.stage == PipelineStage.DO_NOT_CONTACT:
            self._audit(lead.lead_id, "GUARDRAIL_BLOCKED", "engine", {"reason": "dnc", "channel": channel.value})
            raise GuardrailViolation(f"Lead {lead.lead_id} is marked Do Not Contact across all channels.")

        if channel == Channel.EMAIL and lead.email_bounced:
            self._audit(lead.lead_id, "GUARDRAIL_BLOCKED", "engine", {"reason": "email_bounced"})
            raise GuardrailViolation(f"Lead {lead.lead_id} has a recorded hard email bounce.")

        policy = self.policies.get(channel)
        if policy is None:
            return

        if not policy.allows_hour(now_utc.hour):
            raise GuardrailViolation(
                f"Channel {channel.value} outside sending window "
                f"({policy.start_hour_utc:02d}:00-{policy.end_hour_utc:02d}:00 UTC)."
            )

        send_date = now_utc.date().isoformat()
        sent_today = self.store.count_sends_on_date(channel, send_date)
        if sent_today >= policy.daily_limit:
            raise GuardrailViolation(
                f"Daily send cap reached for {channel.value} ({sent_today}/{policy.daily_limit})."
            )

        corp_domain = extract_corporate_domain(lead.email)
        if corp_domain:
            domain_sends = self.store.count_domain_sends_on_date(corp_domain, send_date)
            if domain_sends >= policy.max_daily_per_domain:
                self._audit(
                    lead.lead_id,
                    "GUARDRAIL_BLOCKED",
                    "engine",
                    {"reason": "domain_cooling", "domain": corp_domain, "count": domain_sends},
                )
                raise GuardrailViolation(
                    f"Account domain cooling limit reached for {corp_domain} "
                    f"({domain_sends}/{policy.max_daily_per_domain} today)."
                )

    def _audit(self, lead_id: Optional[str], event_type: str, actor: str, details: dict[str, Any]) -> None:
        self.store.add_audit_event(
            AuditEvent(
                event_id=f"evt_{uuid.uuid4().hex[:10]}",
                lead_id=lead_id,
                event_type=event_type,
                actor=actor,
                details=details,
            )
        )
