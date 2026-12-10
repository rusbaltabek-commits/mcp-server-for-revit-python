# -*- coding: utf-8 -*-
"""Route handlers must run in the Revit API context.

pyRevit Routes runs a handler through an ExternalEvent (Revit API context)
only when its signature has a `uiapp`, `uidoc` or `doc` argument; otherwise it
runs on the HTTP server thread, where reading the Revit API is unsafe (e.g.
every document then reports IsReadOnly=True). The revit_mcp/ modules import
pyRevit, so they are checked by parsing their source instead of importing.
"""
import ast
from pathlib import Path

API_ARGS = {"uiapp", "uidoc", "doc"}

# Handlers intentionally kept off the API thread: /status/ is the discovery
# probe and must answer even while Revit is busy or shows a dialog.
OFF_THREAD_ALLOWED = {"revit_status"}

REVIT_MCP = Path(__file__).resolve().parents[2] / "revit_mcp"


def _route_handlers():
    for path in sorted(REVIT_MCP.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            for dec in node.decorator_list:
                if (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr == "route"
                ):
                    yield path.name, node
                    break


def test_routes_found():
    assert len(list(_route_handlers())) > 10


def test_route_handlers_request_api_context():
    missing = [
        "{}:{} {}".format(fname, node.lineno, node.name)
        for fname, node in _route_handlers()
        if node.name not in OFF_THREAD_ALLOWED
        and not API_ARGS & {a.arg for a in node.args.args}
    ]
    assert missing == []
