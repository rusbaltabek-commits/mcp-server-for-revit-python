# -*- coding: utf-8 -*-
"""Tools to see and switch between several running Revit instances.

Each Revit with pyRevit gets its own Routes port (48884, 48885, ...). The
agent can work in a separate "worker" Revit, so long jobs never freeze the
Revit the user is working in.
"""

import json
from typing import Optional

from mcp.server.fastmcp import Context
from . import connection


def _summary(inst):
    keys = (
        "port",
        "process_id",
        "revit_version",
        "document_title",
        "open_documents",
        "background_documents",
        "status",
    )
    out = {k: inst[k] for k in keys if k in inst}
    out["is_current_target"] = inst.get("port") == connection.get_port()
    return out


def register_instance_tools(mcp):
    """Register Revit instance discovery/switching tools."""

    @mcp.tool()
    async def list_revit_instances(ctx: Context = None) -> str:
        """List every running Revit that has the MCP routes loaded.

        Shows each instance's port, process id, Revit version, active
        document, open/background documents, and which one tool calls
        currently go to (is_current_target). Use use_revit_instance to switch.
        """
        instances = await connection.discover()
        return json.dumps(
            {
                "status": "success",
                "current_target_port": connection.get_port(),
                "instances": [_summary(i) for i in instances],
                "count": len(instances),
                "scanned_ports": connection.scan_ports(),
            },
            indent=2,
            ensure_ascii=False,
        )

    @mcp.tool()
    async def use_revit_instance(
        port: Optional[int] = None,
        process_id: Optional[int] = None,
        ctx: Context = None,
    ) -> str:
        """Send all following tool calls to another running Revit instance.

        Pick it by `port` or by `process_id` (see list_revit_instances).
        Typical use: the user works in their Revit (port 48884) while you
        work in a second, minimized Revit started with launch_revit - switch
        back to the user's instance when the job is done if needed.

        Args:
            port: pyRevit Routes port of the instance (e.g. 48885).
            process_id: Windows process id of the Revit instance.
        """
        if port is None and process_id is None:
            return json.dumps(
                {"status": "error", "error": "Give port or process_id."}, indent=2
            )

        target = None
        if port is not None:
            target = await connection.probe(int(port))
        else:
            for inst in await connection.discover():
                if inst.get("process_id") == process_id:
                    target = inst
                    break

        if not target:
            instances = await connection.discover()
            return json.dumps(
                {
                    "status": "error",
                    "error": "No Revit MCP instance found for {}.".format(
                        "port {}".format(port)
                        if port is not None
                        else "process id {}".format(process_id)
                    ),
                    "running_instances": [_summary(i) for i in instances],
                },
                indent=2,
                ensure_ascii=False,
            )

        previous = connection.get_port()
        connection.set_port(target["port"])
        return json.dumps(
            {
                "status": "success",
                "message": "Tool calls now go to the Revit instance on port {} "
                "(was {}).".format(target["port"], previous),
                "instance": _summary(target),
            },
            indent=2,
            ensure_ascii=False,
        )
