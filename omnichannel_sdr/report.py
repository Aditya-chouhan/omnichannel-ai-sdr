"""Self-contained static HTML audit report generator (XSS-safe via html.escape)."""

from __future__ import annotations

import html
from pathlib import Path

from .engine import OmnichannelSDREngine


def generate_html_report(engine: OmnichannelSDREngine, output_path: str | Path) -> Path:
    """Render unified leads, cross-channel threads, sequence pauses, and audit log to HTML."""
    leads = engine.store.list_leads()
    summary = engine.store.pipeline_summary()
    events = engine.store.list_audit_events(limit=50)

    lead_cards: list[str] = []
    for lead in leads:
        thread = engine.store.list_thread(lead.lead_id)
        enrollments = engine.store.list_enrollments_for_lead(lead.lead_id)
        thread_html = "".join(
            f'<div class="msg"><span class="pill">{html.escape(m.channel.value.upper())} · '
            f'{html.escape(m.direction.upper())}</span> '
            f'<span>{html.escape(m.body)}</span></div>'
            for m in thread
        )
        enr_html = "".join(
            f'<div class="meta">Sequence <code>{html.escape(e.sequence_id)}</code>: '
            f'<strong>{html.escape(e.status.value)}</strong>'
            f'{(" — " + html.escape(e.pause_reason)) if e.pause_reason else ""}</div>'
            for e in enrollments
        )
        flags = []
        if lead.dnc:
            flags.append('<span class="flag red">DNC</span>')
        if lead.email_bounced:
            flags.append('<span class="flag amber">EMAIL BOUNCED</span>')
        lead_cards.append(
            f"""
            <article class="card">
              <div class="card-top">
                <div>
                  <h3>{html.escape(lead.full_name)}</h3>
                  <div class="meta">{html.escape(lead.title)} @ {html.escape(lead.company)}</div>
                  <div class="meta">{html.escape(lead.email or "")}</div>
                </div>
                <div>
                  <span class="stage">{html.escape(lead.stage.value)}</span>
                  {"".join(flags)}
                </div>
              </div>
              {enr_html}
              <div class="thread">{thread_html or '<div class="meta">No messages recorded.</div>'}</div>
            </article>
            """
        )

    audit_rows = "".join(
        f"<tr><td>{html.escape(e.created_at)}</td><td><code>{html.escape(e.event_type)}</code></td>"
        f"<td>{html.escape(e.lead_id or '-')}</td><td>{html.escape(e.actor)}</td>"
        f"<td><code>{html.escape(str(e.details))}</code></td></tr>"
        for e in events
    )

    stat_pills = "".join(
        f'<div class="stat"><div class="stat-val">{count}</div><div class="stat-lbl">{html.escape(stage)}</div></div>'
        for stage, count in sorted(summary.items())
    )

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>Omnichannel AI SDR — Execution Audit Report</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", sans-serif; background: #FAF7F2; color: #1F1E1D; margin: 0; padding: 36px 24px; }}
    .wrap {{ max-width: 1040px; margin: 0 auto; }}
    h1 {{ font-size: 28px; margin-bottom: 6px; }}
    .sub {{ color: #6E675F; margin-bottom: 24px; }}
    .stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-bottom: 24px; }}
    .stat, .card {{ background: #FFF; border: 1px solid #E8E2DA; border-radius: 16px; padding: 18px 20px; }}
    .stat-val {{ font-size: 26px; font-weight: 700; color: #D97757; }}
    .stat-lbl {{ font-size: 12px; color: #6E675F; text-transform: uppercase; }}
    .cards {{ display: flex; flex-direction: column; gap: 16px; margin-bottom: 28px; }}
    .card-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 10px; }}
    .meta {{ font-size: 13px; color: #6E675F; margin-bottom: 4px; }}
    .stage, .flag, .pill {{ display: inline-block; font-size: 11px; font-weight: 700; padding: 3px 8px; border-radius: 999px; background: #FDF0EB; color: #D97757; }}
    .flag.red {{ background: #FEE2E2; color: #B91C1C; margin-left: 6px; }}
    .flag.amber {{ background: #FEF3C7; color: #B45309; margin-left: 6px; }}
    .thread {{ background: #FAF7F2; border: 1px solid #E8E2DA; border-radius: 12px; padding: 12px; margin-top: 10px; }}
    .msg {{ font-size: 13px; padding: 6px 0; border-bottom: 1px solid #E8E2DA; }}
    .msg:last-child {{ border-bottom: none; }}
    table {{ width: 100%; border-collapse: collapse; background: #FFF; border: 1px solid #E8E2DA; border-radius: 14px; overflow: hidden; font-size: 12px; }}
    th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid #E8E2DA; }}
    th {{ background: #F4EFE6; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>Omnichannel AI SDR — Audit Report</h1>
    <div class="sub">Synthetic end-to-end simulation proving cross-channel sequence auto-pause, bounce suppression, and global DNC.</div>
    <div class="stats">{stat_pills}</div>
    <section class="cards">{"".join(lead_cards)}</section>
    <h2 style="font-size:18px; margin-bottom:10px;">Immutable Audit Trail</h2>
    <table>
      <thead><tr><th>Timestamp</th><th>Event</th><th>Lead</th><th>Actor</th><th>Details</th></tr></thead>
      <tbody>{audit_rows}</tbody>
    </table>
  </div>
</body>
</html>
"""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    return out
