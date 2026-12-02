"""PostgreSQL persistence for staff work queues and dashboard metrics."""

import json
import uuid

import db


def create_case(thread_id: str, ticket: str, customer_email: str, created_by: str) -> str:
    case_id = uuid.uuid4().hex
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO support_cases (case_id, thread_id, ticket, customer_email, created_by, status)
               VALUES (%s, %s, %s, %s, %s, 'processing')""",
            (case_id, thread_id, ticket, customer_email, created_by),
        )
    return case_id


def save_case_state(thread_id: str, values: dict, *, pending: bool = False, failed: bool = False) -> str:
    """Mirror the current LangGraph result into the staff work queue."""
    decision = values.get("decision")
    if failed:
        status = "failed"
    elif decision == "rejected":
        status = "escalated"
    elif values.get("delivery") or decision in ("auto", "approved", "edited", "chat"):
        status = "completed"
    elif pending:
        status = "pending_approval"
    else:
        status = "processing"

    with db.connect() as conn:
        conn.execute(
            """UPDATE support_cases
               SET status = %s, category = %s, response_mode = %s, decision = %s,
                   draft = %s, final_reply = %s, risk_reasons = %s::jsonb,
                   updated_at = now(),
                   completed_at = CASE WHEN %s = 'completed' THEN COALESCE(completed_at, now())
                                       WHEN %s = 'escalated' THEN COALESCE(completed_at, now())
                                       ELSE NULL END
               WHERE thread_id = %s""",
            (status, values.get("category"), values.get("response_mode"), decision,
             values.get("draft"), values.get("final_reply"),
             json.dumps(values.get("risk_reasons", [])), status, status, thread_id),
        )
    return status


def dashboard_counts() -> dict[str, int]:
    with db.connect() as conn:
        row = conn.execute(
            """SELECT
                 COUNT(*) FILTER (WHERE status = 'completed' AND completed_at >= now() - interval '7 days') AS week,
                 COUNT(*) FILTER (WHERE status = 'completed'
                   AND completed_at >= current_date - interval '1 day' AND completed_at < current_date) AS yesterday,
                 COUNT(*) FILTER (WHERE status = 'completed' AND completed_at >= current_date) AS today,
                 COUNT(*) FILTER (WHERE status = 'pending_approval' AND created_at >= current_date) AS pending_today
               FROM support_cases"""
        ).fetchone()
    return {name: int(row[name] or 0) for name in ("week", "yesterday", "today", "pending_today")}


def pending_cases() -> list[dict]:
    with db.connect() as conn:
        return conn.execute(
            """SELECT case_id, thread_id, ticket, customer_email, created_by, category,
                      draft, risk_reasons, created_at
               FROM support_cases WHERE status = 'pending_approval'
               ORDER BY created_at ASC"""
        ).fetchall()
