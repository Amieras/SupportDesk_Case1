import importlib
import sys
from types import SimpleNamespace


def test_employee_and_customer_roles_resolve_to_separate_workspaces(monkeypatch):
    monkeypatch.setitem(sys.modules, "streamlit", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "auth", SimpleNamespace())
    sys.modules.pop("auth_ui", None)
    auth_ui = importlib.import_module("auth_ui")

    assert auth_ui.workspace_for_role("emp") == "staff"
    assert auth_ui.workspace_for_role("customer") == "customer"
    assert auth_ui.workspace_for_role("unexpected") == "customer"
