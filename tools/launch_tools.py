# -*- coding: utf-8 -*-
"""Launch and discovery tools for Revit instances"""

import os
import subprocess
import json
import anyio
from mcp.server.fastmcp import Context
from .utils import format_response
from . import connection


def _find_revit_installations():
    """Scan the system for installed Revit versions.

    Checks Windows Registry and common filesystem paths.
    Returns a list of {"year": str, "path": str} sorted newest-first.
    """
    found = {}

    # Strategy 1: Windows Registry
    try:
        import winreg

        base_key_path = r"SOFTWARE\Autodesk\Revit"
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                base_key = winreg.OpenKey(hive, base_key_path)
                i = 0
                while True:
                    try:
                        subkey_name = winreg.EnumKey(base_key, i)
                        i += 1
                        # Subkeys are often like "Autodesk Revit 2025"
                        # Extract the year from the subkey name
                        year = None
                        for token in subkey_name.split():
                            if token.isdigit() and len(token) == 4:
                                year = token
                                break

                        if not year:
                            continue

                        subkey = winreg.OpenKey(base_key, subkey_name)
                        # Try common value names for install path
                        for value_name in (
                            "InstallationLocation",
                            "InstallPath",
                            "",
                        ):
                            try:
                                val, _ = winreg.QueryValueEx(
                                    subkey, value_name
                                )
                                if val and os.path.isdir(val):
                                    exe = os.path.join(val, "Revit.exe")
                                    if os.path.isfile(exe):
                                        found[year] = exe
                                    break
                            except OSError:
                                continue
                        winreg.CloseKey(subkey)
                    except OSError:
                        break
                winreg.CloseKey(base_key)
            except OSError:
                continue
    except ImportError:
        pass  # Not on Windows

    # Strategy 2: Filesystem fallback
    program_files = os.environ.get(
        "ProgramFiles", r"C:\Program Files"
    )
    for year in range(2027, 2019, -1):
        year_str = str(year)
        if year_str in found:
            continue
        exe = os.path.join(
            program_files, "Autodesk", "Revit {}".format(year_str), "Revit.exe"
        )
        if os.path.isfile(exe):
            found[year_str] = exe

    # Sort newest-first
    installations = [
        {"year": y, "path": p}
        for y, p in sorted(found.items(), key=lambda x: x[0], reverse=True)
    ]
    return installations


def _select_revit(installations, version=None):
    """Pick a Revit installation by version year, or the latest available."""
    if not installations:
        return None
    if version:
        for inst in installations:
            if inst["year"] == str(version):
                return inst
        return None
    return installations[0]


def _build_launch_command(revit_path, file_path=None, language=None, nosplash=False):
    """Construct the subprocess argument list for launching Revit."""
    args = [revit_path]
    if language:
        args.extend(["/language", language])
    if nosplash:
        args.append("/nosplash")
    if file_path:
        args.append(file_path)
    return args


# Win32 ShowWindow command: show minimized without taking focus away from
# the window the user is working in.
SW_SHOWMINNOACTIVE = 7
STARTF_USESHOWWINDOW = 0x00000001


def _minimized_startupinfo():
    """STARTUPINFO asking Windows to start the process minimized (no focus)."""
    if os.name != "nt":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= STARTF_USESHOWWINDOW
    si.wShowWindow = SW_SHOWMINNOACTIVE
    return si


def _minimize_process_windows(pid):
    """Minimize every visible top-level window of a process, without focus.

    Revit does not always honour the minimized start-up hint (its main
    window is created after the splash screen), so this is applied again
    once the instance is ready. Returns the number of windows minimized.
    """
    if os.name != "nt" or not pid:
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        handles = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _collect(hwnd, _lparam):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid and user32.IsWindowVisible(hwnd):
                handles.append(hwnd)
            return True

        user32.EnumWindows(_collect, 0)
        for hwnd in handles:
            user32.ShowWindow(hwnd, SW_SHOWMINNOACTIVE)
        return len(handles)
    except Exception:
        return 0


async def _wait_for_new_instance(known_ports, ctx, timeout, pid=None,
                                 poll_interval=5, discover=None):
    """Wait for a Revit MCP instance on a port that was not in use before.

    pyRevit gives a newly started Revit the next free Routes port, so the
    new instance is the one answering on a port outside `known_ports`
    (preferring the one whose process id matches the launched process).
    """
    import time

    discover = discover or connection.discover
    known = set(known_ports or [])
    start = time.time()
    while time.time() - start < timeout:
        elapsed = int(time.time() - start)
        if ctx:
            await ctx.info(
                "Waiting for the new Revit instance... ({}s / {}s)".format(
                    elapsed, timeout
                )
            )
        try:
            new = [i for i in await discover() if i["port"] not in known]
        except Exception:
            new = []
        if new:
            for inst in new:
                if pid and inst.get("process_id") == pid:
                    return True, inst
            return True, new[0]
        await anyio.sleep(poll_interval)
    return False, None


async def _wait_for_revit_ready(revit_get, ctx, timeout, poll_interval=5):
    """Poll the pyRevit Routes status endpoint until Revit responds.

    Considers Revit "ready" when the endpoint responds at all (200 or 503),
    since launching without a file means no active document but Routes is active.
    """
    import time

    start = time.time()
    while time.time() - start < timeout:
        elapsed = int(time.time() - start)
        if ctx:
            await ctx.info(
                "Waiting for Revit to be ready... ({}s / {}s)".format(
                    elapsed, timeout
                )
            )
        try:
            response = await revit_get("/status/", ctx=None, timeout=5.0)
            # Any valid response (dict or error string from a real HTTP response)
            # means pyRevit Routes is active
            if isinstance(response, dict):
                return True, response
            # A string starting with "Error: 5" means HTTP 5xx — server is up
            if isinstance(response, str) and response.startswith("Error: 5"):
                return True, {"status": "active_no_document"}
        except Exception:
            pass
        await anyio.sleep(poll_interval)

    return False, None


def register_launch_tools(mcp, revit_get):
    """Register Revit launch and discovery tools with the MCP server."""

    @mcp.tool()
    async def list_revit_installations(ctx: Context) -> str:
        """Discover all Revit versions installed on this system.

        Returns a list of installed Revit versions with their executable paths.
        Use this to check what's available before calling launch_revit.
        """
        try:
            installations = _find_revit_installations()
        except Exception as e:
            return json.dumps(
                {"status": "error", "error": str(e)}, indent=2
            )

        if not installations:
            return json.dumps(
                {
                    "status": "success",
                    "installations": [],
                    "message": "No Revit installations found. "
                    "Checked Windows Registry and common install paths.",
                },
                indent=2,
            )

        return json.dumps(
            {
                "status": "success",
                "installations": installations,
                "count": len(installations),
            },
            indent=2,
        )

    @mcp.tool()
    async def launch_revit(
        ctx: Context,
        file_path: str = None,
        version: str = None,
        language: str = None,
        timeout: int = 120,
        minimized: bool = False,
        switch_to_new: bool = True,
    ) -> str:
        """Launch Revit on this machine, optionally opening a file.

        Finds installed Revit versions automatically. After launching, polls
        the pyRevit Routes health endpoint until Revit is ready for MCP tools.

        Several Revits can run side by side: pyRevit gives each one its own
        port (48884, 48885, ...). If the user already has Revit open, this
        starts a SEPARATE instance - a "worker" you can use for long or heavy
        jobs without freezing the user's Revit - and, with switch_to_new=True
        (default), all following tool calls go to the new instance. Use
        list_revit_instances / use_revit_instance to see and switch targets.
        A second instance needs plenty of RAM (often 4-8 GB more).

        For workshared (central model) files, Revit will show its native
        worksharing dialog on open. Use the open_document tool after launch
        for more control over worksharing options like detach from central.

        Args:
            file_path: Path to a .rvt, .rfa, or .rte file to open. Optional.
            version: Revit version year (e.g. "2025"). Uses latest if omitted.
            language: Language code (e.g. "ENU", "FRA"). Optional.
            timeout: Seconds to wait for Revit readiness (default 120).
            minimized: Start Revit minimized without stealing focus from the
                user's window (Windows). Note that dialogs a minimized Revit
                shows stay hidden and block MCP calls until dismissed.
            switch_to_new: Point subsequent tool calls at the newly started
                instance (default True).
        """
        # Validate file path if provided
        if file_path:
            if not os.path.isfile(file_path):
                return json.dumps(
                    {
                        "status": "error",
                        "error": "File not found: {}".format(file_path),
                    },
                    indent=2,
                )
            ext = os.path.splitext(file_path)[1].lower()
            if ext not in (".rvt", ".rfa", ".rte"):
                return json.dumps(
                    {
                        "status": "error",
                        "error": "Unsupported file type '{}'. "
                        "Expected .rvt, .rfa, or .rte".format(ext),
                    },
                    indent=2,
                )

        # Find installations
        try:
            installations = _find_revit_installations()
        except Exception as e:
            return json.dumps(
                {
                    "status": "error",
                    "error": "Failed to scan for Revit installations: {}".format(
                        str(e)
                    ),
                },
                indent=2,
            )

        if not installations:
            return json.dumps(
                {
                    "status": "error",
                    "error": "No Revit installations found on this system.",
                },
                indent=2,
            )

        # Select version
        selected = _select_revit(installations, version)
        if not selected:
            available = ", ".join(i["year"] for i in installations)
            return json.dumps(
                {
                    "status": "error",
                    "error": "Revit {} not found. Available versions: {}".format(
                        version, available
                    ),
                },
                indent=2,
            )

        # Remember which Revit instances already run, so the new one can be
        # told apart by its (new) Routes port.
        try:
            existing = await connection.discover()
        except Exception:
            existing = []
        known_ports = [i["port"] for i in existing]

        # Build and launch
        cmd = _build_launch_command(
            selected["path"], file_path, language, nosplash=minimized
        )

        try:
            popen_kwargs = {}
            if minimized:
                startupinfo = _minimized_startupinfo()
                if startupinfo is not None:
                    popen_kwargs["startupinfo"] = startupinfo
            process = subprocess.Popen(cmd, **popen_kwargs)
        except OSError as e:
            return json.dumps(
                {
                    "status": "error",
                    "error": "Failed to launch Revit: {}".format(str(e)),
                    "attempted_path": selected["path"],
                },
                indent=2,
            )

        if ctx:
            await ctx.info(
                "Revit {} launched. Waiting for pyRevit Routes to become available...".format(
                    selected["year"]
                )
            )

        # Poll for readiness of the NEW instance
        ready, status_response = await _wait_for_new_instance(
            known_ports, ctx, timeout, pid=getattr(process, "pid", None)
        )

        result = {
            "status": "success",
            "revit_version": selected["year"],
            "revit_path": selected["path"],
            "file_opened": file_path,
            "revit_ready": ready,
            "process_id": getattr(process, "pid", None),
            "other_instances_running": len(existing),
        }

        if ready:
            port = status_response.get("port")
            result["port"] = port
            result["message"] = (
                "Revit {} is running and pyRevit Routes is active on port {}.".format(
                    selected["year"], port
                )
            )
            if minimized:
                result["windows_minimized"] = _minimize_process_windows(
                    status_response.get("process_id")
                    or getattr(process, "pid", None)
                )
            if switch_to_new and port:
                connection.set_port(port)
                result["now_targeting_port"] = port
                if existing:
                    result["message"] += (
                        " Tool calls now go to this new instance; the user's "
                        "Revit (port {}) is untouched. Use use_revit_instance "
                        "to switch back.".format(
                            ", ".join(str(p) for p in known_ports)
                        )
                    )
            result["revit_status"] = status_response
        else:
            result["message"] = (
                "Revit {} was launched but did not respond within {} seconds. "
                "Ensure pyRevit is installed and Routes Server is enabled in "
                "pyRevit Settings.".format(selected["year"], timeout)
            )

        if file_path:
            result["worksharing_note"] = (
                "If this is a workshared (central) file, Revit will show its "
                "native dialog for creating a local copy. For programmatic "
                "control over worksharing options (detach, audit), use the "
                "open_document tool after Revit is ready."
            )

        return json.dumps(result, indent=2)
