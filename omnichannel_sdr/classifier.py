"""Reply intent classification and channel-native response drafting."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Optional

from .llm import LLMReplyAdapter
from .models import Channel, Lead, ReplyIntent


@dataclass(frozen=True)
class TriageResult:
    intent: ReplyIntent
    confidence: float
    reasoning: str
    proposed_reply: str
    requires_manual_edit: bool = False


# Ordered by safety priority: UNSUBSCRIBE must always win over polite framing.
_INTENT_RULES: list[tuple[ReplyIntent, float, tuple[str, ...], str]] = [
    (
        ReplyIntent.UNSUBSCRIBE,
        0.99,
        (
            r"\bunsubscribe\b",
            r"\bremove (me|my email|my number)\b",
            r"\bstop (messaging|emailing|contacting|reaching out|texting)\b",
            r"\btake me off\b",
            r"\bdo not (contact|email|message|reach out)\b",
            r"\bnever contact\b",
            r"\bopt[- ]?out\b",
            r"\blose my (email|number|contact)\b",
            r"\bdelete my (email|data|contact)\b",
            r"\bdon'?t (reach out|email|message|contact) (me )?again\b",
        ),
        "Explicit or soft opt-out / removal request detected.",
    ),
    (
        ReplyIntent.OUT_OF_OFFICE,
        0.96,
        (
            r"\bout of (the )?office\b",
            r"\booo\b",
            r"\bauto[- ]?reply\b",
            r"\bon (vacation|pto|parental leave|annual leave)\b",
            r"\baway from (my )?desk\b",
            r"\breturning on\b",
            r"\blimited access to email\b",
        ),
        "Automated out-of-office / away notice detected.",
    ),
    (
        ReplyIntent.REFERRAL,
        0.91,
        (
            r"\b(reach out to|talk to|speak with|contact|ping|loop in|cc'?ing)\s+[a-z]+\b",
            r"\bwrong person\b",
            r"\bi'?m not the (right|best) person\b",
            r"\bhandles? (this|outbound|revops|sales|growth)\b",
            r"\btry reaching\b",
        ),
        "Prospect redirected to another stakeholder or marked wrong person.",
    ),
    (
        ReplyIntent.MEETING_REQUESTED,
        0.94,
        (
            r"\blet'?s (talk|chat|meet|connect|hop on a call)\b",
            r"\bsend (me )?(your )?(calendar|calendly|cal\.com|times|slots|link)\b",
            r"\bbook a (call|time|meeting|demo)\b",
            r"\bwhat times work\b",
            r"\bavailable (this|next) week\b",
            r"\bopen to a quick call\b",
        ),
        "Prospect explicitly requested a call or scheduling link.",
    ),
    (
        ReplyIntent.INTERESTED,
        0.88,
        (
            r"\bsounds interesting\b",
            r"\btell me more\b",
            r"\bsend (over )?(more )?(info|details|case study|deck|pricing)\b",
            r"\bcurious about\b",
            r"\bhow does (it|this) work\b",
            r"\byes[, ]+please\b",
            r"\bworth a look\b",
        ),
        "Positive curiosity or request for additional information.",
    ),
    (
        ReplyIntent.NOT_NOW,
        0.86,
        (
            r"\bnot (a priority|the right time|now|looking right now)\b",
            r"\bcircle back\b",
            r"\breach out (in|next) (q[1-4]|month|quarter|year)\b",
            r"\bcheck back (in|next)\b",
            r"\bbudget (is )?frozen\b",
            r"\btoo busy right now\b",
            r"\bfocusing on other priorities\b",
        ),
        "Timing deferral; prospect asked to revisit later.",
    ),
    (
        ReplyIntent.OBJECTION,
        0.83,
        (
            r"\balready (using|have|use)\b",
            r"\btoo expensive\b",
            r"\bno budget\b",
            r"\bwe built (this|it) in[- ]house\b",
            r"\bnot a fit\b",
            r"\bhappy with our current\b",
        ),
        "Competitive, pricing, or status-quo objection detected.",
    ),
]


class ReplyClassifier:
    """Classifies inbound replies and drafts channel-appropriate responses.

    Evaluation order:
    1. Deterministic opt-out safety pre-check (never miss an unsubscribe).
    2. Optional custom `llm_fn` or configured `LLMReplyAdapter` (OpenRouter/OpenAI/Anthropic).
    3. Deterministic rule fallback + `min_confidence` fail-closed gate.
    """

    def __init__(
        self,
        calendar_link: str = "https://cal.example.com/intro-15m",
        llm_fn: Optional[Callable[[Lead, Channel, str], TriageResult]] = None,
        llm_adapter: Optional[LLMReplyAdapter] = None,
        min_confidence: float = 0.70,
    ) -> None:
        self.calendar_link = calendar_link
        self.llm_fn = llm_fn
        self.llm_adapter = llm_adapter or LLMReplyAdapter()
        self.min_confidence = min_confidence

    def classify_and_draft(self, lead: Lead, channel: Channel, text: str) -> TriageResult:
        normalized = text.strip().lower()

        # 1. Fail-closed safety invariant: explicit opt-outs ALWAYS win regardless of LLM output.
        unsubscribe_intent, unsub_conf, unsub_patterns, unsub_reason = _INTENT_RULES[0]
        for pattern in unsub_patterns:
            if re.search(pattern, normalized):
                return TriageResult(
                    intent=unsubscribe_intent,
                    confidence=unsub_conf,
                    reasoning=unsub_reason,
                    proposed_reply="",
                    requires_manual_edit=False,
                )

        # 2. Custom callback hook
        if self.llm_fn is not None:
            res = self.llm_fn(lead, channel, text)
            return self._apply_confidence_gate(lead, channel, res)

        # 3. Live LLM adapter if API key is configured
        if self.llm_adapter.is_configured:
            llm_out = self.llm_adapter.classify(lead, channel, text)
            if llm_out is not None:
                res = TriageResult(
                    intent=ReplyIntent(llm_out["intent"]),
                    confidence=float(llm_out["confidence"]),
                    reasoning=llm_out["reasoning"],
                    proposed_reply=llm_out["proposed_reply"]
                    or self._build_draft(lead, channel, ReplyIntent(llm_out["intent"])),
                )
                return self._apply_confidence_gate(lead, channel, res)

        # 4. Deterministic rule engine
        for intent, confidence, patterns, reason in _INTENT_RULES[1:]:
            for pattern in patterns:
                if re.search(pattern, normalized):
                    return TriageResult(
                        intent=intent,
                        confidence=confidence,
                        reasoning=reason,
                        proposed_reply=self._build_draft(lead, channel, intent),
                        requires_manual_edit=False,
                    )

        return TriageResult(
            intent=ReplyIntent.UNCLEAR,
            confidence=0.55,
            reasoning="No high-confidence intent pattern matched; routed for manual operator review.",
            proposed_reply=self._build_draft(lead, channel, ReplyIntent.UNCLEAR),
            requires_manual_edit=True,
        )

    def _apply_confidence_gate(
        self, lead: Lead, channel: Channel, result: TriageResult
    ) -> TriageResult:
        if result.intent != ReplyIntent.UNSUBSCRIBE and result.confidence < self.min_confidence:
            return TriageResult(
                intent=ReplyIntent.UNCLEAR,
                confidence=result.confidence,
                reasoning=(
                    f"Confidence {result.confidence:.2f} below {self.min_confidence:.2f} threshold "
                    f"(raw={result.intent.value}): {result.reasoning}"
                ),
                proposed_reply=self._build_draft(lead, channel, ReplyIntent.UNCLEAR),
                requires_manual_edit=True,
            )
        return result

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

        if intent == ReplyIntent.REFERRAL:
            return (
                f"Appreciate the pointer, {first_name}. I'll reach out to them directly and won't "
                "crowd your inbox further."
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
