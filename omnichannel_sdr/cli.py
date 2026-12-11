"""Command-line interface and deterministic offline demo for Omnichannel AI SDR."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .engine import OmnichannelSDREngine
from .models import Channel
from .store import SDRStore


def run_demo(output_path: Optional[str] = None) -> dict:
    """Execute an end-to-end multi-channel outreach & AI reply triage simulation."""
    engine = OmnichannelSDREngine(store=SDRStore(":memory:"))
    fixed_now = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)

    # 1. Register unified leads across Email, LinkedIn, and WhatsApp
    maya = engine.register_lead(
        full_name="Maya Lin",
        email="maya.lin@acmecloud.io",
        linkedin_url="https://linkedin.com/in/mayalin",
        whatsapp_number="+14155550199",
        company="Acme Cloud",
        title="VP Revenue Operations",
    )
    devon = engine.register_lead(
        full_name="Devon Brooks",
        email="devon@vectorlabs.ai",
        linkedin_url="https://linkedin.com/in/devonbrooks",
        company="VectorLabs",
        title="Head of Growth",
    )
    priya = engine.register_lead(
        full_name="Priya Nair",
        email="priya@finscale.com",
        whatsapp_number="+14155550144",
        company="FinScale",
        title="CRO",
    )

    # 2. Send initial multi-channel outbound touches inside business hours
    engine.send_outbound(
        maya.lead_id,
        Channel.EMAIL,
        subject="Unifying Email + LinkedIn replies at Acme Cloud",
        body="Hi Maya — noticed Acme Cloud is scaling outbound across 3 regions...",
        now_utc=fixed_now,
    )
    engine.send_outbound(
        devon.lead_id,
        Channel.LINKEDIN,
        body="Devon — saw your post on multi-channel reply routing at VectorLabs.",
        now_utc=fixed_now,
    )
    engine.send_outbound(
        priya.lead_id,
        Channel.WHATSAPP,
        body="Hi Priya, quick note following up on our FinScale outbound audit.",
        now_utc=fixed_now,
    )

    # 3. Ingest replies on DIFFERENT channels for the same unified leads
    d_maya = engine.ingest_reply(
        maya.lead_id,
        Channel.LINKEDIN,
        body="Saw your email too — looks relevant. Let's hop on a call next week, send your calendar.",
    )
    d_devon = engine.ingest_reply(
        devon.lead_id,
        Channel.LINKEDIN,
        body="Sounds interesting, can you send over more details on how reply triage works?",
    )
    d_priya = engine.ingest_reply(
        priya.lead_id,
        Channel.WHATSAPP,
        body="Please remove me from this list and do not contact me again.",
    )

    # 4. Human-in-the-loop approval for Maya & Devon (Priya is auto-DNC'd)
    engine.approve_draft(d_maya.draft_id, now_utc=fixed_now)
    engine.approve_draft(d_devon.draft_id, now_utc=fixed_now)

    report = {
        "pipeline_summary": engine.store.pipeline_summary(),
        "pending_queue_count": len(engine.store.list_pending_drafts()),
        "leads": {
            "maya": {
                "stage": engine.store.get_lead(maya.lead_id).stage.value,
                "dnc": engine.store.get_lead(maya.lead_id).dnc,
                "thread_length": len(engine.store.list_thread(maya.lead_id)),
                "classified_intent": d_maya.intent.value,
            },
            "devon": {
                "stage": engine.store.get_lead(devon.lead_id).stage.value,
                "dnc": engine.store.get_lead(devon.lead_id).dnc,
                "thread_length": len(engine.store.list_thread(devon.lead_id)),
                "classified_intent": d_devon.intent.value,
            },
            "priya": {
                "stage": engine.store.get_lead(priya.lead_id).stage.value,
                "dnc": engine.store.get_lead(priya.lead_id).dnc,
                "dnc_reason": engine.store.get_lead(priya.lead_id).dnc_reason,
                "classified_intent": d_priya.intent.value,
                "draft_status": d_priya.status.value,
            },
        },
    }

    if output_path:
        Path(output_path).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="omnichannel-sdr",
        description="Unified multi-channel AI SDR outbound and reply triage engine.",
    )
    parser.add_argument("--db", default="omnichannel_sdr.db", help="Path to SQLite database file.")
    sub = parser.add_subparsers(dest="command", required=True)

    demo_cmd = sub.add_parser("demo", help="Run deterministic multi-channel demo simulation.")
    demo_cmd.add_argument("--out", help="Optional path to write JSON execution output.")

    sub.add_parser("queue", help="List all pending human-approval reply drafts.")
    sub.add_parser("stats", help="Show lead pipeline stage counts.")

    args = parser.parse_args()

    if args.command == "demo":
        result = run_demo(output_path=args.out)
        print(json.dumps(result, indent=2))
        return 0

    store = SDRStore(args.db)
    try:
        if args.command == "queue":
            drafts = [
                {
                    "draft_id": d.draft_id,
                    "lead_id": d.lead_id,
                    "channel": d.channel.value,
                    "intent": d.intent.value,
                    "confidence": d.confidence,
                    "proposed_reply": d.proposed_reply,
                }
                for d in store.list_pending_drafts()
            ]
            print(json.dumps(drafts, indent=2))
            return 0

        if args.command == "stats":
            print(json.dumps(store.pipeline_summary(), indent=2))
            return 0
    finally:
        store.close()

    return 0
