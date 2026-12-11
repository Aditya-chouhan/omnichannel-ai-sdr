"""SQLite persistence layer for unified leads, messages, drafts, and rate limits."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator, Optional

from .models import (
    Channel,
    DraftAction,
    DraftStatus,
    Lead,
    Message,
    PipelineStage,
    ReplyIntent,
    utc_now_iso,
)


class SDRStore:
    """Thread-safe SQLite store backing leads, omnichannel threads, and approval queue."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._init_schema()

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def _init_schema(self) -> None:
        with self.transaction() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS leads (
                    lead_id TEXT PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    email TEXT UNIQUE,
                    linkedin_url TEXT UNIQUE,
                    whatsapp_number TEXT UNIQUE,
                    company TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    stage TEXT NOT NULL,
                    dnc INTEGER NOT NULL DEFAULT 0,
                    dnc_reason TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    lead_id TEXT NOT NULL REFERENCES leads(lead_id) ON DELETE CASCADE,
                    channel TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    subject TEXT,
                    body TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS draft_actions (
                    draft_id TEXT PRIMARY KEY,
                    lead_id TEXT NOT NULL REFERENCES leads(lead_id) ON DELETE CASCADE,
                    inbound_message_id TEXT NOT NULL REFERENCES messages(message_id) ON DELETE CASCADE,
                    channel TEXT NOT NULL,
                    intent TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    reasoning TEXT NOT NULL,
                    proposed_reply TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS channel_send_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT NOT NULL,
                    lead_id TEXT NOT NULL REFERENCES leads(lead_id) ON DELETE CASCADE,
                    sent_date TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_messages_lead ON messages(lead_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_drafts_status ON draft_actions(status, created_at);
                CREATE INDEX IF NOT EXISTS idx_send_log_channel_date ON channel_send_log(channel, sent_date);
                """
            )

    def upsert_lead(self, lead: Lead) -> Lead:
        now = utc_now_iso()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO leads (
                    lead_id, full_name, email, linkedin_url, whatsapp_number,
                    company, title, stage, dnc, dnc_reason, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(lead_id) DO UPDATE SET
                    full_name = excluded.full_name,
                    email = COALESCE(excluded.email, leads.email),
                    linkedin_url = COALESCE(excluded.linkedin_url, leads.linkedin_url),
                    whatsapp_number = COALESCE(excluded.whatsapp_number, leads.whatsapp_number),
                    company = excluded.company,
                    title = excluded.title,
                    stage = excluded.stage,
                    dnc = excluded.dnc,
                    dnc_reason = excluded.dnc_reason,
                    updated_at = excluded.updated_at
                """,
                (
                    lead.lead_id,
                    lead.full_name,
                    lead.email.lower() if lead.email else None,
                    lead.linkedin_url,
                    lead.whatsapp_number,
                    lead.company,
                    lead.title,
                    lead.stage.value,
                    1 if lead.dnc else 0,
                    lead.dnc_reason,
                    lead.created_at,
                    now,
                ),
            )
        return self.get_lead(lead.lead_id)  # type: ignore[return-value]

    def get_lead(self, lead_id: str) -> Optional[Lead]:
        row = self._conn.execute("SELECT * FROM leads WHERE lead_id = ?", (lead_id,)).fetchone()
        return self._row_to_lead(row) if row else None

    def find_lead_by_handle(
        self,
        email: Optional[str] = None,
        linkedin_url: Optional[str] = None,
        whatsapp_number: Optional[str] = None,
    ) -> Optional[Lead]:
        if email:
            row = self._conn.execute("SELECT * FROM leads WHERE email = ?", (email.lower(),)).fetchone()
            if row:
                return self._row_to_lead(row)
        if linkedin_url:
            row = self._conn.execute(
                "SELECT * FROM leads WHERE linkedin_url = ?", (linkedin_url,)
            ).fetchone()
            if row:
                return self._row_to_lead(row)
        if whatsapp_number:
            row = self._conn.execute(
                "SELECT * FROM leads WHERE whatsapp_number = ?", (whatsapp_number,)
            ).fetchone()
            if row:
                return self._row_to_lead(row)
        return None

    def set_lead_stage(self, lead_id: str, stage: PipelineStage) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE leads SET stage = ?, updated_at = ? WHERE lead_id = ?",
                (stage.value, utc_now_iso(), lead_id),
            )

    def mark_dnc(self, lead_id: str, reason: str) -> None:
        now = utc_now_iso()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE leads
                SET dnc = 1, dnc_reason = ?, stage = ?, updated_at = ?
                WHERE lead_id = ?
                """,
                (reason, PipelineStage.DO_NOT_CONTACT.value, now, lead_id),
            )

    def add_message(self, message: Message) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO messages (message_id, lead_id, channel, direction, subject, body, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message.message_id,
                    message.lead_id,
                    message.channel.value,
                    message.direction,
                    message.subject,
                    message.body,
                    message.created_at,
                ),
            )

    def list_thread(self, lead_id: str) -> list[Message]:
        rows = self._conn.execute(
            "SELECT * FROM messages WHERE lead_id = ? ORDER BY created_at ASC", (lead_id,)
        ).fetchall()
        return [
            Message(
                message_id=r["message_id"],
                lead_id=r["lead_id"],
                channel=Channel(r["channel"]),
                direction=r["direction"],
                subject=r["subject"],
                body=r["body"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def add_draft(self, draft: DraftAction) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO draft_actions (
                    draft_id, lead_id, inbound_message_id, channel, intent,
                    confidence, reasoning, proposed_reply, status, created_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    draft.draft_id,
                    draft.lead_id,
                    draft.inbound_message_id,
                    draft.channel.value,
                    draft.intent.value,
                    draft.confidence,
                    draft.reasoning,
                    draft.proposed_reply,
                    draft.status.value,
                    draft.created_at,
                    draft.resolved_at,
                ),
            )

    def get_draft(self, draft_id: str) -> Optional[DraftAction]:
        row = self._conn.execute(
            "SELECT * FROM draft_actions WHERE draft_id = ?", (draft_id,)
        ).fetchone()
        return self._row_to_draft(row) if row else None

    def list_pending_drafts(self) -> list[DraftAction]:
        rows = self._conn.execute(
            "SELECT * FROM draft_actions WHERE status = ? ORDER BY created_at ASC",
            (DraftStatus.PENDING_APPROVAL.value,),
        ).fetchall()
        return [self._row_to_draft(r) for r in rows]

    def resolve_draft(
        self,
        draft_id: str,
        status: DraftStatus,
        final_reply: Optional[str] = None,
    ) -> DraftAction:
        now = utc_now_iso()
        with self.transaction() as conn:
            if final_reply is not None:
                conn.execute(
                    """
                    UPDATE draft_actions
                    SET status = ?, proposed_reply = ?, resolved_at = ?
                    WHERE draft_id = ?
                    """,
                    (status.value, final_reply, now, draft_id),
                )
            else:
                conn.execute(
                    "UPDATE draft_actions SET status = ?, resolved_at = ? WHERE draft_id = ?",
                    (status.value, now, draft_id),
                )
        draft = self.get_draft(draft_id)
        if draft is None:
            raise KeyError(f"Draft not found: {draft_id}")
        return draft

    def record_send(self, channel: Channel, lead_id: str, sent_date_utc: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO channel_send_log (channel, lead_id, sent_date, created_at) VALUES (?, ?, ?, ?)",
                (channel.value, lead_id, sent_date_utc, utc_now_iso()),
            )

    def count_sends_on_date(self, channel: Channel, sent_date_utc: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM channel_send_log WHERE channel = ? AND sent_date = ?",
            (channel.value, sent_date_utc),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def pipeline_summary(self) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT stage, COUNT(*) AS cnt FROM leads GROUP BY stage"
        ).fetchall()
        return {r["stage"]: int(r["cnt"]) for r in rows}

    @staticmethod
    def _row_to_lead(row: sqlite3.Row) -> Lead:
        return Lead(
            lead_id=row["lead_id"],
            full_name=row["full_name"],
            email=row["email"],
            linkedin_url=row["linkedin_url"],
            whatsapp_number=row["whatsapp_number"],
            company=row["company"],
            title=row["title"],
            stage=PipelineStage(row["stage"]),
            dnc=bool(row["dnc"]),
            dnc_reason=row["dnc_reason"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _row_to_draft(row: sqlite3.Row) -> DraftAction:
        return DraftAction(
            draft_id=row["draft_id"],
            lead_id=row["lead_id"],
            inbound_message_id=row["inbound_message_id"],
            channel=Channel(row["channel"]),
            intent=ReplyIntent(row["intent"]),
            confidence=float(row["confidence"]),
            reasoning=row["reasoning"],
            proposed_reply=row["proposed_reply"],
            status=DraftStatus(row["status"]),
            created_at=row["created_at"],
            resolved_at=row["resolved_at"],
        )
