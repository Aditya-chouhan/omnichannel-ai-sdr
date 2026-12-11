"""Unit tests for the Omnichannel AI SDR engine."""

from __future__ import annotations

from datetime import datetime, timezone
import unittest

from omnichannel_sdr import (
    Channel,
    ChannelPolicy,
    OmnichannelSDREngine,
    PipelineStage,
    ReplyIntent,
)
from omnichannel_sdr.cli import run_demo
from omnichannel_sdr.engine import GuardrailViolation
from omnichannel_sdr.models import DraftStatus
from omnichannel_sdr.store import SDRStore


class TestOmnichannelSDREngine(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = OmnichannelSDREngine(store=SDRStore(":memory:"))
        self.in_window = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.engine.store.close()

    def test_lead_deduplication_across_channels(self) -> None:
        l1 = self.engine.register_lead(
            full_name="Alex Rivera",
            email="alex@northstar.io",
            linkedin_url="https://linkedin.com/in/alexrivera",
            company="Northstar",
        )
        l2 = self.engine.register_lead(
            full_name="Alex Rivera",
            linkedin_url="https://linkedin.com/in/alexrivera",
            company="Northstar",
        )
        self.assertEqual(l1.lead_id, l2.lead_id)

    def test_cross_channel_reply_triage_and_approval(self) -> None:
        lead = self.engine.register_lead(
            full_name="Sam Patel",
            email="sam@orbital.dev",
            linkedin_url="https://linkedin.com/in/sampatel",
            company="Orbital",
        )
        self.engine.send_outbound(
            lead.lead_id,
            Channel.EMAIL,
            subject="Quick question",
            body="Hi Sam, exploring how Orbital handles reply routing.",
            now_utc=self.in_window,
        )
        draft = self.engine.ingest_reply(
            lead.lead_id,
            Channel.LINKEDIN,
            body="Saw your email — let's hop on a call, send your calendar.",
        )
        self.assertEqual(draft.intent, ReplyIntent.MEETING_REQUESTED)
        self.assertEqual(draft.status, DraftStatus.PENDING_APPROVAL)
        self.assertEqual(self.engine.store.get_lead(lead.lead_id).stage, PipelineStage.ACTION_REQUIRED)

        sent = self.engine.approve_draft(draft.draft_id, now_utc=self.in_window)
        self.assertEqual(sent.channel, Channel.LINKEDIN)
        self.assertEqual(self.engine.store.get_lead(lead.lead_id).stage, PipelineStage.MEETING_BOOKED)
        self.assertEqual(len(self.engine.store.list_thread(lead.lead_id)), 3)

    def test_unsubscribe_triggers_global_dnc(self) -> None:
        lead = self.engine.register_lead(
            full_name="Jordan Lee",
            email="jordan@acme.co",
            whatsapp_number="+14155550111",
            company="Acme",
        )
        draft = self.engine.ingest_reply(
            lead.lead_id,
            Channel.WHATSAPP,
            body="Please unsubscribe and remove me from your list.",
        )
        self.assertEqual(draft.intent, ReplyIntent.UNSUBSCRIBE)
        self.assertEqual(draft.status, DraftStatus.AUTO_BLOCKED)

        updated = self.engine.store.get_lead(lead.lead_id)
        self.assertTrue(updated.dnc)
        self.assertEqual(updated.stage, PipelineStage.DO_NOT_CONTACT)

        with self.assertRaises(GuardrailViolation):
            self.engine.send_outbound(
                lead.lead_id,
                Channel.EMAIL,
                body="Following up anyway",
                now_utc=self.in_window,
            )

    def test_sending_window_and_daily_cap_guardrails(self) -> None:
        policies = {
            Channel.EMAIL: ChannelPolicy(Channel.EMAIL, daily_limit=1, start_hour_utc=9, end_hour_utc=17)
        }
        eng = OmnichannelSDREngine(store=SDRStore(":memory:"), policies=policies)
        try:
            lead = eng.register_lead(full_name="Taylor Kim", email="taylor@kestrel.ai", company="Kestrel")
            outside_window = datetime(2026, 12, 11, 2, 0, tzinfo=timezone.utc)
            with self.assertRaises(GuardrailViolation):
                eng.send_outbound(lead.lead_id, Channel.EMAIL, body="Too early", now_utc=outside_window)

            inside_window = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
            eng.send_outbound(lead.lead_id, Channel.EMAIL, body="First touch", now_utc=inside_window)

            with self.assertRaises(GuardrailViolation):
                eng.send_outbound(lead.lead_id, Channel.EMAIL, body="Exceeds daily cap", now_utc=inside_window)
        finally:
            eng.store.close()

    def test_reject_draft_snoozes_lead(self) -> None:
        lead = self.engine.register_lead(full_name="Chris Wu", email="chris@zenith.io", company="Zenith")
        draft = self.engine.ingest_reply(
            lead.lead_id,
            Channel.EMAIL,
            body="Not a priority right now, circle back in Q2.",
        )
        self.assertEqual(draft.intent, ReplyIntent.NOT_NOW)
        resolved = self.engine.reject_draft(draft.draft_id, snooze_lead=True)
        self.assertEqual(resolved.status, DraftStatus.REJECTED)
        self.assertEqual(self.engine.store.get_lead(lead.lead_id).stage, PipelineStage.SNOOZED)

    def test_demo_end_to_end(self) -> None:
        report = run_demo()
        self.assertEqual(report["pending_queue_count"], 0)
        self.assertEqual(report["leads"]["maya"]["stage"], "meeting_booked")
        self.assertEqual(report["leads"]["devon"]["stage"], "waiting_on_prospect")
        self.assertTrue(report["leads"]["priya"]["dnc"])


if __name__ == "__main__":
    unittest.main()
