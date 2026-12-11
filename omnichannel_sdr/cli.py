"""Command-line interface and deterministic simulation for Omnichannel AI SDR."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .engine import GuardrailViolation, OmnichannelSDREngine
from .mcp_server import SDRMCPServer
from .models import Channel, SequenceStep
from .report import generate_html_report
from .server import build_http_server
from .store import SDRStore


def build_demo_engine() -> tuple[OmnichannelSDREngine, dict[str, Any]]:
    """Run a deterministic end-to-end simulation covering sequences, replies, bounces, and DNC."""
    engine = OmnichannelSDREngine(store=SDRStore(":memory:"))
    fixed_now = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)

    seq = engine.create_sequence(
        name="3-Channel Outbound Cadence",
        sequence_id="seq_omni_v1",
        steps=[
            SequenceStep(
                step_index=0,
                channel=Channel.EMAIL,
                delay_hours=0,
                subject_template="Unifying Email + LinkedIn replies at {{company}}",
                body_template="Hi {{first_name}} — noticed {{company}} is scaling outbound...",
            ),
            SequenceStep(
                step_index=1,
                channel=Channel.LINKEDIN,
                delay_hours=48,
                body_template="{{first_name}} — sent a quick note on reply triage for {{company}}.",
            ),
        ],
    )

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
    alex = engine.register_lead(
        full_name="Alex Chen",
        email="alex.chen@bouncedcorp.io",
        linkedin_url="https://linkedin.com/in/alexchen-ops",
        company="BouncedCorp",
        title="Head of Sales",
    )

    # Enroll Maya into the multi-channel sequence and run Step 0 (Email)
    engine.enroll_lead(seq.sequence_id, maya.lead_id, start_at=fixed_now)
    seq_step0 = engine.advance_sequences(now_utc=fixed_now)

    # Direct touches for Devon, Priya, Alex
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

    # Simulate Smartlead hard bounce for Alex -> blocks Email while keeping LinkedIn intact
    engine.ingest_bounce(alex.lead_id, reason="550 5.1.1 User Unknown", provider="smartlead")
    alex_email_blocked = False
    try:
        engine.send_outbound(alex.lead_id, Channel.EMAIL, body="Test after bounce", now_utc=fixed_now)
    except GuardrailViolation:
        alex_email_blocked = True

    # Maya replies on LinkedIn -> automatically pauses her Email/LinkedIn sequence
    d_maya = engine.ingest_reply(
        maya.lead_id,
        Channel.LINKEDIN,
        body="Saw your email too — looks relevant. Let's hop on a call next week, send your calendar.",
        provider="unipile",
    )
    d_devon = engine.ingest_reply(
        devon.lead_id,
        Channel.LINKEDIN,
        body="Not the right person — please reach out to Sarah in RevOps.",
        provider="heyreach",
    )
    d_priya = engine.ingest_reply(
        priya.lead_id,
        Channel.WHATSAPP,
        body="Please remove me from this list and do not contact me again.",
        provider="whatsapp_cloud",
    )

    engine.approve_draft(d_maya.draft_id, now_utc=fixed_now)
    engine.approve_draft(d_devon.draft_id, now_utc=fixed_now)

    maya_enr = engine.store.list_enrollments_for_lead(maya.lead_id)[0]
    report = {
        "pipeline_summary": engine.store.pipeline_summary(),
        "pending_queue_count": len(engine.store.list_pending_drafts()),
        "sequence_step0_sent": seq_step0["sent_count"],
        "leads": {
            "maya": {
                "stage": engine.store.get_lead(maya.lead_id).stage.value,
                "dnc": engine.store.get_lead(maya.lead_id).dnc,
                "sequence_status": maya_enr.status.value,
                "sequence_pause_reason": maya_enr.pause_reason,
                "thread_length": len(engine.store.list_thread(maya.lead_id)),
                "classified_intent": d_maya.intent.value,
            },
            "devon": {
                "stage": engine.store.get_lead(devon.lead_id).stage.value,
                "classified_intent": d_devon.intent.value,
                "thread_length": len(engine.store.list_thread(devon.lead_id)),
            },
            "priya": {
                "stage": engine.store.get_lead(priya.lead_id).stage.value,
                "dnc": engine.store.get_lead(priya.lead_id).dnc,
                "classified_intent": d_priya.intent.value,
                "draft_status": d_priya.status.value,
            },
            "alex": {
                "email_bounced": engine.store.get_lead(alex.lead_id).email_bounced,
                "email_send_blocked": alex_email_blocked,
            },
        },
    }
    return engine, report


def run_demo(output_path: Optional[str] = None) -> dict[str, Any]:
    engine, report = build_demo_engine()
    try:
        if output_path:
            out = Path(output_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report
    finally:
        engine.store.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="omnichannel-sdr",
        description="Unified multi-channel AI SDR outbound, sequence, and reply triage engine.",
    )
    parser.add_argument("--db", default="omnichannel_sdr.db", help="Path to SQLite database file.")
    sub = parser.add_subparsers(dest="command", required=True)

    demo_cmd = sub.add_parser("demo", help="Run deterministic multi-channel demo simulation.")
    demo_cmd.add_argument("--out", help="Optional path to write JSON execution output.")

    report_cmd = sub.add_parser("report", help="Generate static HTML audit report from demo run.")
    report_cmd.add_argument("--out", default="docs/demo-report.html", help="Output HTML path.")

    serve_cmd = sub.add_parser("serve", help="Start HTTP webhook/REST server & Operator Console.")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8787)

    sub.add_parser("mcp", help="Run native MCP stdio JSON-RPC 2.0 server.")

    imp_cmd = sub.add_parser("import-leads", help="Bulk import leads from CSV or JSONL.")
    imp_cmd.add_argument("path", help="Path to .csv or .jsonl file.")
    imp_cmd.add_argument("--sequence-id", help="Optional sequence ID to enroll imported leads.")

    sub.add_parser("queue", help="List all pending human-approval reply drafts.")
    sub.add_parser("stats", help="Show lead pipeline stage counts.")

    args = parser.parse_args()

    if args.command == "demo":
        result = run_demo(output_path=args.out)
        print(json.dumps(result, indent=2))
        return 0

    if args.command == "report":
        engine, _ = build_demo_engine()
        try:
            out_path = generate_html_report(engine, args.out)
            print(f"Generated audit report: {out_path}")
            return 0
        finally:
            engine.store.close()

    store = SDRStore(args.db)
    engine = OmnichannelSDREngine(store=store)
    try:
        if args.command == "serve":
            server = build_http_server(engine, host=args.host, port=args.port)
            print(f"Omnichannel AI SDR Console & API listening on http://{args.host}:{args.port}")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                server.shutdown()
            return 0

        if args.command == "mcp":
            SDRMCPServer(engine).serve_stdio()
            return 0

        if args.command == "import-leads":
            res = engine.bulk_import_leads(args.path, sequence_id=args.sequence_id)
            print(json.dumps(res, indent=2))
            return 0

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
