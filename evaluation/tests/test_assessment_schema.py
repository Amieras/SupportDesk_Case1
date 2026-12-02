from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def test_schema_supports_account_roles_email_codes_and_case_dashboard():
    schema = (PROJECT / "schema.sql").read_text(encoding="utf-8").lower()

    assert "create table if not exists users" in schema
    assert "alter table users add column if not exists role" in schema
    assert "role" in schema and "'emp'" in schema and "'customer'" in schema
    assert "create table if not exists account_challenges" in schema
    assert "create table if not exists support_cases" in schema
    assert "completed_at" in schema and "pending_approval" in schema
