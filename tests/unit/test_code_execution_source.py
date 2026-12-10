# -*- coding: utf-8 -*-
"""execute_code (revit_mcp/code_execution.py) checks.

The module imports pyRevit and only runs inside Revit, so its source is
parsed instead of imported.
"""
import ast
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "revit_mcp" / "code_execution.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))


def _namespace_keys():
    for node in ast.walk(TREE):
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "namespace" for t in node.targets)
            and isinstance(node.value, ast.Dict)
        ):
            return {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
    raise AssertionError("namespace dict not found")


def test_namespace_exposes_system():
    # Agent code often uses System.Int64 etc. without importing it.
    assert {"doc", "DB", "System"} <= _namespace_keys()


def test_agent_code_failure_is_not_logged_as_error():
    # logger.error pops pyRevit's output window in the user's Revit; the
    # failure is already returned to the caller in the response.
    for node in ast.walk(TREE):
        if isinstance(node, ast.ExceptHandler) and node.name == "exec_error":
            calls = [
                n.func.attr
                for n in ast.walk(node)
                if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id == "logger"
            ]
            assert calls and "error" not in calls and "critical" not in calls
            return
    raise AssertionError("except ... as exec_error block not found")
