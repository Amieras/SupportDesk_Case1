import importlib
import sys
from types import SimpleNamespace

import pytest


class Result:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class FakeConnection:
    def __init__(self, existing=None):
        self.existing = existing
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, params=()):
        self.statements.append((query, params))
        if "SELECT user_id FROM users" in query:
            return Result(self.existing)
        if "FROM users" in query and self.existing is not None:
            return Result(self.existing)
        return Result()


@pytest.fixture

def auth_module(monkeypatch):
    fake_db = SimpleNamespace(connect=lambda: None)
    monkeypatch.setitem(sys.modules, "db", fake_db)
    sys.modules.pop("auth", None)
    module = importlib.import_module("auth")
    monkeypatch.setattr(module, "db", fake_db)
    yield module
    sys.modules.pop("auth", None)


def test_signup_validates_email_and_minimum_password(auth_module):
    assert auth_module.validate_email("person@example.com") is True
    assert auth_module.validate_email("not-an-email") is False
    assert auth_module.validate_password("1234567") is False
    assert auth_module.validate_password("12345678") is True


def test_existing_email_is_rejected_before_any_verification_email(auth_module, monkeypatch):
    connection = FakeConnection(existing={"user_id": 42})
    auth_module.db.connect = lambda: connection
    sent = []
    monkeypatch.setattr(auth_module.gmail_tool, "send_email", lambda *args: sent.append(args))

    ok, message = auth_module.begin_signup("A Customer", "EXISTING@example.com", "a-secure-pass")

    assert not ok
    assert "email existed in the system" in message.lower()
    assert "please log in" in message.lower()
    assert "forgot password" in message.lower()
    assert not sent
    assert not any("INSERT INTO account_challenges" in sql for sql, _ in connection.statements)


def test_signup_email_format_is_checked_before_database_access(auth_module):
    touched = []
    auth_module.db.connect = lambda: touched.append(True)

    ok, message = auth_module.begin_signup("A Customer", "invalid", "a-secure-pass")

    assert not ok
    assert "email" in message.lower()
    assert not touched


def test_successful_login_returns_employee_role(auth_module):
    password = "valid-passphrase"
    connection = FakeConnection(existing={
        "user_id": 9, "full_name": "Staff Member", "email": "staff@example.com",
        "password_hash": auth_module.hash_password(password), "is_active": True, "role": "emp",
    })
    auth_module.db.connect = lambda: connection

    success, user = auth_module.login_user("STAFF@example.com", password)

    assert success is True
    assert user["role"] == "emp"


def test_account_deletion_requires_the_correct_password(auth_module):
    connection = FakeConnection(existing={
        "user_id": 9, "password_hash": auth_module.hash_password("correct-passphrase"),
    })
    auth_module.db.connect = lambda: connection

    success, message = auth_module.delete_account("person@example.com", "wrong-password")

    assert success is False
    assert "not deleted" in message.lower()
    assert not any("DELETE FROM users" in sql for sql, _ in connection.statements)
