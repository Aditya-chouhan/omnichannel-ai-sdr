"""Reply intent classification and channel-native response drafting."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Optional

from .models import Channel, Lead, ReplyIntent


@dataclass(frozen=True)
class TriageResult:
    intent: ReplyIntent
    confidence: float
    reasoning: str
    proposed_reply: str


_INTENT_RULES: list[tuple[ReplyIntent, float, tuple[str, ...], str]] = [
    (
        ReplyIntent.UNSUBSCRIBE,
        0.98,
        (
            r"\bunsubscribe\b",
            r"\bremove me\b",
            r"\bstop (messaging|emailing|contacting)\b",
            r"\btake me off\b",
            r"\bdo not contact\b",
            r"\bopt out\b",
        ),
        "Explicit opt-out or removal phrase detected.",
    ),
    (
        ReplyIntent.OUT_OF_OFFICE,
        0.96,
        (
            r"\bout of office\b",
            r"\booo\b",
            r"\bauto[- ]?reply\b",
            r"\bon vacation\b",
            r"\baway from (my )?desk\b",
            r"\breturning on\b",
        ),
        "Automated out-of-office / away notice detected.",
    ),
    (
        ReplyIntent.MEETING_REQUESTED,
        0.94,
        (
            r"\blet'?s (talk|chat|meet|connect|hop on a call)\b",
            r"\bsend (me )?(your )?(calendar|calendly|times|slots)\b",
            r"\bbook a (call|time|meeting|demo)\b",
            r"\bwhat times work\b",
            r"\bavailable (this|next) week\b",
        ),
        "Prospect explicitly requested a call or scheduling link.",
    ),
    (
        ReplyIntent.INTERESTED,
        0.88,
        (
            r"\bsounds interesting\b",
            r"\btell me more\b",
            r"\bsend (over )?(more )?(info|details|case study|deck)\b",
            r"\bcurious about\b",
            r"\bhow does it work\b",
            r"\byes[, ]+please\b",
        ),
        "Positive curiosity or request for additional information.",
    ),
    (
        ReplyIntent.NOT_NOW,
        0.86,
        (
            r"\bnot (a priority|the right time|now)\b",
            r"\bcircle back\b",
            r"\breach out (in|next) (q[1-4]|month|quarter|year)\b",
            r"\bbudget (is )?frozen\b",
            r"\btoo busy right now\b",
        ),
        "Timing deferral; prospect asked to revisit later.",
    ),
    (
        ReplyIntent.OBJECTION,
        0.82,
        (
            r"\balready (using|have)\b",
            r"\btoo expensive\b",
            r"\bno budget\b",
            r"\bwe built (this|it) in[- ]house\b",
            r"\bnot a fit\b",
        ),
        "Competitive, pricing, or status-quo objection detected.",
    ),
]


class ReplyClassifier:
    """Classifies inbound replies and drafts channel-appropriate responses.

    Supports an optional external LLM callback for custom inference while
    providing deterministic, zero-latency fallback classification out of the box.
    """

    def __init__(
        self,
        calendar_link: str = "https://cal.example.com/intro-15m",
        llm_fn: Optional[Callable[[Lead, Channel, str], TriageResult]] = None,
    ) -> None:
        self.calendar_link = calendar_link
        self.llm_fn = llm_fn

    def classify_and_draft(self, lead: Lead, channel: Channel, text: str) -> TriageResult:
        if self.llm_fn is not None:
            return self.llm_fn(lead, channel, text)

        normalized = text.strip().lower()
        for intent, confidence, patterns, reason in _INTENT_RULES:
            for pattern in patterns:
                if re.search(pattern, normalized):
                    return TriageResult(
                        intent=intent,
                        confidence=confidence,
                        reasoning=reason,
                        proposed_reply=self._build_draft(lead, channel, intent),
                    )

        return TriageResult(
            intent=ReplyIntent.UNCLEAR,
            confidence=0.55,
            reasoning="No high-confidence intent pattern matched; queued for human review.",
            proposed_reply=self._build_draft(lead, channel, ReplyIntent.UNCLEAR),
        )

    def _build_draft(self, lead: Lead, channel: Channel, intent: ReplyIntent) -> str:
        first_name = (lead.full_name.split()[0] if lead.full_name else "there").strip()
        company = lead.company or "your team"

        if intent == ReplyIntent.UNSUBSCRIBE:
            return ""

        if intent == ReplyIntent.OUT_OF_OFFICE:
            return (
                f"Thanks for the heads up, {first_name} — hope you're having a great break. "
                "I'll follow up once you're back."
            )

        if intent == ReplyIntent.MEETING_REQUESTED:
            if channel == Channel.WHATSAPP:
                return (
                    f"Sounds great {first_name}! Here's my calendar to grab 15 mins: "
                    f"{self.calendar_link} — or let me know two slots that work for you."
                )
            return (
                f"Hi {first_name},\n\n"
                f"Great — you can grab a 15-minute slot that fits your schedule here: {self.calendar_link}.\n\n"
                "Looking forward to comparing notes on how we can help "
                f"{company}."
            )

        if intent == ReplyIntent.INTERESTED:
            if channel == Channel.LINKEDIN:
                return (
                    f"Appreciate it, {first_name}. Happy to share the 2-minute breakdown for {company} — "
                    f"would you prefer I send the summary here or grab 15 mins ({self.calendar_link})?"
                )
            return (
                f"Hi {first_name},\n\n"
                f"Glad this is relevant for {company}. In short, we consolidate multi-channel outbound "
                "and reply triage into a single workflow with human approval before anything sends.\n\n"
                f"Open to a quick 15-min walkthrough? {self.calendar_link}"
            )

        if intent == ReplyIntent.NOT_NOW:
            return (
                f"Understood, {first_name} — appreciate the transparency. "
                "I'll snooze this and check back in next quarter."
            )

        if intent == ReplyIntent.OBJECTION:
            return (
                f"Makes total sense, {first_name}. Most teams we speak with already have pieces of this in place — "
                "usually the gap is unifying reply context across Email, LinkedIn, and WhatsApp in one queue. "
                "Happy to leave it here unless that becomes a bottleneck."
            )

        return (
            f"Thanks for getting back to me, {first_name}. "
            "Could you share a bit more context on what's top of mind for "
            f"{company} right now?"
        )
