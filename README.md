# Omnichannel AI SDR

> Unified multi-channel outbound and AI reply triage engine across **Email**, **LinkedIn**, and **WhatsApp** — with global Do-Not-Contact guardrails, sending windows, and a human-in-the-loop approval queue.

[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg)](pyproject.toml)
[![Tests](https://img.shields.io/badge/Tests-Passing%20(6%2F6)-brightgreen.svg)](tests/test_engine.py)
[![Dependencies](https://img.shields.io/badge/Runtime%20Deps-Zero%20(Stdlib%20Only)-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## Why This Exists

Most outbound stacks split a single prospect across four disconnected tools: one sequencer for email, another for LinkedIn, another for WhatsApp, and a CRM that lags behind all three.

When a prospect replies on LinkedIn to an email you sent yesterday:
- The email sequencer keeps sending follow-ups because it never saw the LinkedIn reply.
- An unsubscribe on WhatsApp fails to suppress the email sequence.
- Replies sit uncategorized across three inboxes.

**Omnichannel AI SDR** collapses outbound state, reply classification, and human approval into a single SQLite-backed state machine with zero external runtime dependencies.

---

## Architecture

```mermaid
flowchart TD
    subgraph Ingestion ["Multi-Channel Inbound"]
        E[Email Reply] --> Norm[Normalize to Unified Lead]
        L[LinkedIn DM] --> Norm
        W[WhatsApp Message] --> Norm
    end

    Norm --> Triage["ReplyClassifier (Intent + Confidence + Channel Draft)"]

    Triage -->|UNSUBSCRIBE| DNC["Global DNC Circuit Breaker (All Channels Blocked)"]
    Triage -->|INTERESTED / MEETING / OBJECTION / OOO| Queue["Action Required Approval Queue"]

    Queue -->|Human Approves / Edits| Guard["Guardrails: DNC Check + UTC Window + Daily Cap"]
    Queue -->|Human Rejects| Snooze["Stage -> SNOOZED"]
    Guard --> Dispatch["Channel-Native Outbound Dispatch"]
```

---

## Core Capabilities

1. **Unified Lead & Thread Identity (`SDRStore`)**
   - Deduplicates prospects across `email`, `linkedin_url`, and `whatsapp_number` into one canonical `Lead` record and chronological `Message` thread.
2. **AI Reply Triage & Channel-Native Drafting (`ReplyClassifier`)**
   - Classifies replies into `INTERESTED`, `MEETING_REQUESTED`, `OBJECTION`, `NOT_NOW`, `OUT_OF_OFFICE`, `UNSUBSCRIBE`, or `UNCLEAR`.
   - Plugs into any custom LLM callback (`llm_fn`) while shipping with a deterministic zero-latency rule engine out of the box.
3. **Human-in-the-Loop Approval Gate**
   - Inbound replies move the lead to `ACTION_REQUIRED` and stage a `DraftAction` (`PENDING_APPROVAL`). Nothing sends autonomously without explicit `approve_draft()`.
4. **Global DNC Circuit Breaker & Channel Guardrails**
   - An `UNSUBSCRIBE` on any channel immediately marks the lead `DO_NOT_CONTACT` across **all** channels and blocks future sends with `GuardrailViolation`.
   - Enforces per-channel UTC sending windows and daily send caps (`EMAIL: 50/day`, `LINKEDIN: 25/day`, `WHATSAPP: 40/day` by default).

---

## Quickstart

```bash
git clone https://github.com/Aditya-chouhan/omnichannel-ai-sdr.git
cd omnichannel-ai-sdr

# Run the end-to-end multi-channel simulation
python3 -m omnichannel_sdr demo

# Run the unit test suite
python3 -m unittest discover -s tests -v
```

### Sample Output (`output/demo-run.json`)

In the included demo:
- **Maya Lin** receives an **Email**, replies on **LinkedIn** requesting a call, gets classified as `meeting_requested`, and moves to `meeting_booked` after approval.
- **Devon Brooks** replies on **LinkedIn** (`interested`), gets a channel-native draft approved, and moves to `waiting_on_prospect`.
- **Priya Nair** replies `"remove me"` on **WhatsApp**, triggering the global `do_not_contact` circuit breaker (`auto_blocked`).

---

## Project Structure

```text
omnichannel-ai-sdr/
├── omnichannel_sdr/
│   ├── __init__.py
│   ├── __main__.py
│   ├── models.py        # Lead, Message, DraftAction, ChannelPolicy, PipelineStage
│   ├── classifier.py    # ReplyClassifier (LLM-pluggable + deterministic fallback)
│   ├── store.py         # SQLite persistence & daily send log
│   ├── engine.py        # OmnichannelSDREngine + GuardrailViolation enforcement
│   └── cli.py           # CLI + deterministic demo runner
├── tests/
│   └── test_engine.py   # 6 unit tests covering dedup, triage, DNC, caps, and demo
├── output/
│   └── demo-run.json    # Committed deterministic demo output
├── pyproject.toml
├── LICENSE
└── README.md
```

---

## License

MIT &copy; 2026 Aditya Chouhan.
