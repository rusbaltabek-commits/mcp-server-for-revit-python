# -*- coding: utf-8 -*-
"""Background documents (document=...) and multiple Revit instances."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tools import connection
from tools.utils import with_document
from tools.element_tools import register_element_tools
from tools.creation_tools import register_creation_tools
from tools.view_tools import register_view_tools
from tools.model_tools import register_model_tools
from tools.colors_tools import register_colors_tools
from tools.code_execution_tools import register_code_execution_tools
from tools.document_tools import register_document_tools
from tools.instance_tools import register_instance_tools
from tools.launch_tools import _wait_for_new_instance, _build_launch_command


# ---- with_document ----

def test_with_document_adds_key_without_mutating():
    data = {"a": 1}
    out = with_document(data, "Project B")
    assert out == {"a": 1, "document": "Project B"}
    assert data == {"a": 1}


def test_with_document_none_is_passthrough():
    data = {"a": 1}
    assert with_document(data, None) is data


# ---- tool wrappers forward document ----

async def test_modify_element_forwards_document(mock_mcp, mock_revit_get, mock_revit_post):
    mock_revit_post.return_value = {"status": "success", "message": "ok"}
    register_element_tools(mock_mcp, mock_revit_get, mock_revit_post)
    await mock_mcp.tools["modify_element"](
        element_id=5, parameters={"Mark": "A"}, document="B.rvt", ctx=None
    )
    assert mock_revit_post.call_args[0][1]["document"] == "B.rvt"


async def test_create_wall_without_document_unchanged(mock_mcp, mock_revit_post):
    mock_revit_post.return_value = {"status": "success", "message": "ok"}
    register_creation_tools(mock_mcp, mock_revit_post)
    await mock_mcp.tools["create_line_based_element"](
        start_x=0, start_y=0, end_x=1, end_y=0, level_name="L1", ctx=None
    )
    assert "document" not in mock_revit_post.call_args[0][1]


async def test_list_levels_uses_post_for_background_document(
    mock_mcp, mock_revit_get, mock_revit_post
):
    mock_revit_post.return_value = {"status": "success", "levels": []}
    register_model_tools(mock_mcp, mock_revit_get, mock_revit_post)
    await mock_mcp.tools["list_levels"](document="B", ctx=None)
    mock_revit_post.assert_called_once_with("/list_levels/", {"document": "B"}, None)
    mock_revit_get.assert_not_called()


async def test_view_tools_document_and_view_name(
    mock_mcp, mock_revit_get, mock_revit_post, mock_revit_image
):
    mock_revit_post.return_value = {"status": "success"}
    register_view_tools(mock_mcp, mock_revit_get, mock_revit_post, mock_revit_image)
    await mock_mcp.tools["get_current_view_info"](
        view_name="Level 1", document="B", ctx=None
    )
    mock_revit_post.assert_called_once_with(
        "/current_view_info/", {"view_name": "Level 1", "document": "B"}, None
    )
    await mock_mcp.tools["get_revit_view"](view_name="Level 1", document="B", ctx=None)
    mock_revit_image.assert_called_once_with(
        "/get_view/Level 1", None, data={"document": "B"}
    )


async def test_color_splash_view_and_document(mock_mcp, mock_revit_get, mock_revit_post):
    mock_revit_post.return_value = {"status": "success", "message": "ok"}
    register_colors_tools(mock_mcp, mock_revit_get, mock_revit_post)
    await mock_mcp.tools["color_splash"](
        category_name="Walls", parameter_name="Mark",
        view_name="Level 1", document="B", ctx=None,
    )
    data = mock_revit_post.call_args[0][1]
    assert data["view_name"] == "Level 1" and data["document"] == "B"


async def test_execute_code_document(mock_mcp, mock_revit_get, mock_revit_post):
    mock_revit_post.return_value = {"status": "success", "output": "x"}
    register_code_execution_tools(mock_mcp, mock_revit_get, mock_revit_post)
    await mock_mcp.tools["execute_revit_code"](code="print(1)", document="B", ctx=None)
    assert mock_revit_post.call_args[0][1]["document"] == "B"


async def test_open_document_background_flag(mock_mcp, mock_revit_get, mock_revit_post):
    mock_revit_post.return_value = {"status": "success", "message": "ok"}
    register_document_tools(mock_mcp, mock_revit_get, mock_revit_post)
    await mock_mcp.tools["open_document"](ctx=None, file_path="C:/b.rvt", background=True)
    assert mock_revit_post.call_args[0][1]["background"] is True
    await mock_mcp.tools["close_document"](ctx=None, save=True, document="b")
    assert mock_revit_post.call_args[0][1] == {"save": True, "document": "b"}


# ---- multiple instances ----

def _fake_revit(pid, title):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({
                "status": "active", "health": "healthy", "api_name": "revit_mcp",
                "process_id": pid, "document_title": title,
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def two_revits(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    a, b = _fake_revit(111, "User model"), _fake_revit(222, "Worker model")
    ports = [a.server_port, b.server_port]
    monkeypatch.setattr(connection, "scan_ports", lambda: list(ports))
    old = connection.get_port()
    connection.set_port(ports[0])
    yield ports
    connection.set_port(old)
    a.shutdown()
    b.shutdown()


async def test_discover_finds_both(two_revits):
    found = await connection.discover()
    assert sorted(i["process_id"] for i in found) == [111, 222]
    assert [i["port"] for i in found] == sorted(two_revits)


async def test_use_revit_instance_switches_target(mock_mcp, two_revits):
    register_instance_tools(mock_mcp)
    result = json.loads(await mock_mcp.tools["use_revit_instance"](process_id=222))
    assert result["status"] == "success"
    assert connection.get_port() == two_revits[1]
    listing = json.loads(await mock_mcp.tools["list_revit_instances"]())
    current = [i for i in listing["instances"] if i["is_current_target"]]
    assert current[0]["process_id"] == 222


async def test_use_revit_instance_unknown_port(mock_mcp, two_revits):
    register_instance_tools(mock_mcp)
    result = json.loads(await mock_mcp.tools["use_revit_instance"](port=1))
    assert result["status"] == "error"
    assert connection.get_port() == two_revits[0]


async def test_wait_for_new_instance_ignores_known_ports():
    calls = {"n": 0}

    async def fake_discover():
        calls["n"] += 1
        found = [{"port": 48884, "process_id": 1}]
        if calls["n"] >= 2:
            found.append({"port": 48885, "process_id": 2})
        return found

    ready, inst = await _wait_for_new_instance(
        [48884], None, timeout=30, pid=2, poll_interval=0, discover=fake_discover
    )
    assert ready and inst["port"] == 48885


def test_build_command_nosplash():
    assert _build_launch_command("R.exe", "a.rvt", nosplash=True) == [
        "R.exe", "/nosplash", "a.rvt"
    ]
