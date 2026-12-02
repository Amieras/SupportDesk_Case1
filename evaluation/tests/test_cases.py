import importlib
import sys
from types import SimpleNamespace


class Result:
    def __init__(self, row=None, rows=None):
        self.row = row
        self.rows = rows or []

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, row=None, rows=None):
        self.row, self.rows = row, rows or []
        self.queries = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, params=()):
        self.queries.append(query)
        return Result(self.row, self.rows)


def load_cases(monkeypatch, connection):
    fake_db = SimpleNamespace(connect=lambda: connection)
    monkeypatch.setitem(sys.modules, "db", fake_db)
    sys.modules.pop("cases", None)
    module = importlib.import_module("cases")
    monkeypatch.setattr(module, "db", fake_db)
    return module


def test_dashboard_reports_completed_week_yesterday_today_and_pending_today(monkeypatch):
    connection = FakeConnection(row={"week": 4, "yesterday": 2, "today": 1, "pending_today": 3})
    cases = load_cases(monkeypatch, connection)

    counts = cases.dashboard_counts()

    assert counts == {"week": 4, "yesterday": 2, "today": 1, "pending_today": 3}
    query = connection.queries[0].lower()
    assert "completed_at" in query
    assert "pending_approval" in query
    assert "current_date" in query


def test_pending_approval_queue_only_returns_pending_cases(monkeypatch):
    expected = [{"thread_id": "thread-1", "ticket": "Review this", "status": "pending_approval"}]
    connection = FakeConnection(rows=expected)
    cases = load_cases(monkeypatch, connection)

    assert cases.pending_cases() == expected
    assert "status = 'pending_approval'" in connection.queries[0].lower()
