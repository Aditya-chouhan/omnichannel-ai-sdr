# Omnichannel AI SDR

> Unified multi-channel outbound, sequence state machine, and AI reply triage engine across **Email**, **LinkedIn**, and **WhatsApp** — with an Operator Triage Console, native MCP server, and fail-closed compliance guardrails.

[![CI](https://github.com/Aditya-chouhan/omnichannel-ai-sdr/actions/workflows/ci.yml/badge.svg)](https://github.com/Aditya-chouhan/omnichannel-ai-sdr/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg)](pyproject.toml)
[![Tests](https://img.shields.io/badge/Tests-12%2F12%20Passing-brightgreen.svg)](tests/test_engine.py)
[![Evals](https://img.shields.io/badge/Reply%20Evals-24%2F24%20(100%25%20DNC%20Recall)-brightgreen.svg)](scripts/run_evals.py)
[![Dependencies](https://img.shields.io/badge/Runtime%20Deps-Zero%20(Stdlib%20Only)-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## Why This Exists

Most outbound stacks split a single prospect across four disconnected tools: one sequencer for email, another for LinkedIn, another for WhatsApp, and a CRM that lags behind all three.

That fragmentation causes three expensive failure modes:
1. **The Cross-Channel Double-Pitch**: A prospect replies on LinkedIn, but your email sequencer doesn't know and fires Step 3 tomorrow morning.
2. **Opt-Out Leaks**: Someone asks to be removed on WhatsApp or replies with a soft opt-out (*"lose my email"*), and your email tool keeps mailing them.
3. **Domain Carpet-Bombing**: Automated sequences blast five people at the same corporate domain in one afternoon.

**Omnichannel AI SDR** collapses lead identity, cross-channel sequences, reply triage, webhook ingestion, and human approval into a single SQLite-backed state machine with **zero external runtime dependencies**.

![Omnichannel AI SDR Architecture](docs/architecture.svg)

---

## Core Engineering Guarantees

| Invariant / Capability | Implemented Mechanism |
|---|---|
| **Unified Lead & Thread Identity** | Deduplicates `email`, `linkedin_url`, and `whatsapp_number` into one canonical `Lead` + chronological `Message` thread in `SDRStore`. |
| **Reply-Pauses-Sequence** | Any inbound reply on Email, LinkedIn, or WhatsApp immediately transitions all `ACTIVE` sequence enrollments for that lead to `PAUSED_ON_REPLY`. |
| **Global DNC Circuit Breaker** | Deterministic opt-out pre-check (100% recall on 24-case eval) locks `DO_NOT_CONTACT` across all 3 channels and stops enrollments (`STOPPED_DNC`). |
| **Hard-Bounce Suppression** | `EMAIL_BOUNCED` webhooks from Resend, Smartlead, or Instantly set `email_bounced=True`, blocking future email sends while preserving LinkedIn/WhatsApp. |
| **Corporate Domain Cooling** | Enforces `max_daily_per_domain` (default `2/day`) on corporate domains while exempting freemail (`gmail.com`, `outlook.com`, etc.). |
| **Idempotency & Token Guard** | Deduplicates duplicate webhook deliveries (`provider_event_id`) and blocks outbound sends containing unresolved `{{tokens}}` or `[INSERT]` placeholders. |
| **Multi-Provider LLM + Fallback** | Supports **OpenRouter**, **OpenAI**, and **Anthropic** via `urllib.request`, wrapped in `<inbound_reply>` prompt-injection delimiters + a `0.70` confidence gate. |
| **Human-in-the-Loop Approval** | Inbound replies stage a `DraftAction` in `ACTION_REQUIRED`. Nothing sends autonomously without explicit approval via Console, CLI, or MCP. |

---

## Quickstart (Zero Dependencies)

```bash
git clone https://github.com/Aditya-chouhan/omnichannel-ai-sdr.git
cd omnichannel-ai-sdr

# 1. Run end-to-end simulation (sequences, cross-channel pause, bounce, DNC)
python3 -m omnichannel_sdr demo

# 2. Run the 12-test unit & integration suite
python3 -m unittest discover -s tests -v

# 3. Run the 24-case adversarial reply triage benchmark
python3 scripts/run_evals.py

# 4. Generate a portable HTML audit report
python3 -m omnichannel_sdr report --out docs/demo-report.html
```

---

## Operator Triage Console & Webhook Server

Launch the zero-dependency HTTP server and interactive Operator Console:

```bash
python3 -m omnichannel_sdr --db sdr.db serve --host 127.0.0.1 --port 8787
```

Open `http://127.0.0.1:8787/` to inspect unified cross-channel threads, review AI intent + confidence + reasoning, edit proposed replies, and click **Approve & Send**, **Snooze**, or **Global DNC**.

### Supported Native Webhook Endpoints
Set `SDR_WEBHOOK_SECRET` to enforce `X-Hub-Signature-256` HMAC-SHA256 verification:

- `POST /webhooks/resend` — Resend inbound replies & `email.bounced`
- `POST /webhooks/smartlead` — Smartlead `EMAIL_REPLY` & `EMAIL_BOUNCE`
- `POST /webhooks/instantly` — Instantly `reply_received` & `email_bounced`
- `POST /webhooks/unipile` — Unipile LinkedIn DMs
- `POST /webhooks/heyreach` — HeyReach LinkedIn message replies
- `POST /webhooks/whatsapp` — Meta WhatsApp Cloud API inbound messages

---

## Native MCP Server (Claude Code / Codex / Cursor)

Work the `ACTION_REQUIRED` queue directly from your AI coding assistant over `stdio` JSON-RPC 2.0:

```json
{
  "mcpServers": {
    "omnichannel-sdr": {
      "command": "python3",
      "args": ["-m", "omnichannel_sdr", "--db", "/path/to/sdr.db", "mcp"]
    }
  }
}
```

Exposed MCP tools: `list_action_required`, `get_lead_thread`, `approve_draft`, `reject_draft`, `mark_dnc`, `ingest_reply`, and `pipeline_stats`.

---

## Bulk Import & Docker

```bash
# Bulk import leads from CSV or JSONL with automatic cross-channel deduplication
python3 -m omnichannel_sdr --db sdr.db import-leads examples/leads.csv

# Or run containerized
docker build -t omnichannel-ai-sdr .
docker run -p 8787:8787 -v sdr_data:/data omnichannel-ai-sdr
```

---

## Trust Boundaries (What Runs Locally vs. Live)

- **Default Safe Mode**: Without API keys (`OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `RESEND_API_KEY`), the engine runs deterministically using `DryRunTransport` and the rule-based triage engine — it makes zero external network calls and sends no live messages.
- **Live Mode**: Setting `RESEND_API_KEY` or wiring `WebhookTransport` enables live outbound dispatch after human approval; setting an LLM key enables live model classification while preserving the deterministic opt-out safety pre-check.

---

## License

MIT &copy; 2026 Aditya Chouhan.
