import ast
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def test_langgraph_includes_channel_classification_and_direct_chat_path():
    source = (PROJECT / "graph.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    literals = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}

    assert "response_mode" in literals
    assert "direct_reply" in literals
    assert "acknowledgement_only" in source
    assert '"human_review", "send", "direct_reply"' in source
