# -*- coding: utf-8 -*-
"""Which Revit instance the MCP server talks to.

pyRevit's Routes server gives every running Revit its own port: the first
instance gets the configured port (48884 by default), the next free one goes
to the second instance (48885), and so on. This module holds the currently
targeted port, so the agent can work in a second Revit (e.g. a minimized
"worker" instance) while the user keeps working in their own Revit.

Configuration (environment variables, read at start-up):
    REVIT_MCP_HOST  host of the pyRevit Routes server (default 127.0.0.1)
    REVIT_MCP_PORT  port to target first (default 48884)
"""

import asyncio
import os

import httpx

DEFAULT_PORT = 48884
# How many ports above the base to scan when discovering instances.
SCAN_SPAN = 10
API_NAME = "revit_mcp"


def _env_port():
    try:
        return int(os.environ.get("REVIT_MCP_PORT", DEFAULT_PORT))
    except ValueError:
        return DEFAULT_PORT


_state = {
    "host": os.environ.get("REVIT_MCP_HOST", "127.0.0.1"),
    "port": _env_port(),
}


def get_host():
    return _state["host"]


def get_port():
    return _state["port"]


def set_port(port):
    _state["port"] = int(port)


def base_url(port=None):
    return "http://{}:{}/{}".format(
        _state["host"], port if port is not None else _state["port"], API_NAME
    )


def scan_ports():
    """Ports to probe: the configured base port upwards, plus the current one."""
    base = min(_env_port(), DEFAULT_PORT)
    ports = list(range(base, base + SCAN_SPAN))
    if _state["port"] not in ports:
        ports.append(_state["port"])
    return ports


async def probe(port, timeout=1.5):
    """Ask one port for /status/.

    Returns the status dict (with "port" added) if a Revit MCP Routes server
    answers there - even with 503, which only means no document is active -
    or None if nothing (or something else) is listening.
    """
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(base_url(port) + "/status/")
    except Exception:
        return None
    try:
        data = response.json()
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("api_name") != API_NAME:
        return None
    data["port"] = port
    return data


async def discover(ports=None, timeout=1.5):
    """Find every running Revit with the MCP routes loaded, sorted by port."""
    ports = list(ports) if ports is not None else scan_ports()
    results = await asyncio.gather(*(probe(p, timeout) for p in ports))
    return sorted((r for r in results if r), key=lambda r: r["port"])
