# -*- coding: utf-8 -*-
"""Document management tools for Revit MCP Server"""

from typing import Optional
from mcp.server.fastmcp import Context
from .utils import format_response, with_document


def register_document_tools(mcp, revit_get, revit_post):
    """Register document management tools with the MCP server."""

    @mcp.tool()
    async def open_document(
        ctx: Context,
        file_path: str,
        detach: bool = False,
        audit: bool = False,
        background: bool = False,
    ) -> str:
        """Open a Revit document file in the running Revit instance.

        Supports workshared (central) files with options to detach from
        central or audit the file on open.

        Background mode (background=True) opens the file WITHOUT a window:
        the user's active document and view are left untouched, so they can
        keep working while you edit this file. Then pass its title as
        `document=` to the other tools (create/modify/delete elements,
        generate_building, materials, curtain walls, list_*, color_splash,
        execute_revit_code, save/sync/close_document). For a central model a
        local copy is created first (unless detach=True), so the central file
        is never edited directly. Note: Revit has one API thread, so the
        user's Revit briefly pauses while each of your calls runs.

        Args:
            file_path: Absolute path to a .rvt, .rfa, or .rte file.
            detach: If True, open detached from central (workshared files only).
                    Preserves worksets but severs the link to the central model.
            audit: If True, audit the file on open to check for corruption.
            background: If True, open without a window (see above).
        """
        data = {
            "file_path": file_path,
            "detach": detach,
            "audit": audit,
        }
        if background:
            data["background"] = True
        response = await revit_post("/open_document/", data, ctx, timeout=120.0)
        return format_response(response)

    @mcp.tool()
    async def list_open_documents(ctx: Context) -> str:
        """List all documents open in Revit, including background ones.

        Each entry says whether it is the active document (the one the user
        sees) and whether it is a background document (no window). Use the
        titles as the `document` argument of other tools.
        """
        response = await revit_get("/list_documents/", ctx)
        return format_response(response)

    @mcp.tool()
    async def close_document(
        ctx: Context,
        save: bool = False,
        document: Optional[str] = None,
    ) -> str:
        """Close a Revit document (the active one unless `document` is given).

        Background documents are closed directly through the API, with no
        dialog. Closing the active document goes through Revit's UI command
        and may show a confirmation dialog.

        Args:
            save: If True, save the document before closing.
                  If False (default), close without saving.
            document: Optional title/path of a background (or other open)
                document to close instead of the active one.
        """
        data = with_document({"save": save}, document)
        response = await revit_post("/close_document/", data, ctx)
        return format_response(response)

    @mcp.tool()
    async def save_document(
        ctx: Context,
        file_path: str = None,
        document: Optional[str] = None,
    ) -> str:
        """Save a Revit document (the active one unless `document` is given).

        If file_path is omitted, saves the document in place.
        If file_path is provided, performs a Save As to the new location.

        Args:
            file_path: Optional path for Save As. If omitted, saves in place.
            document: Optional title/path of a background (or other open)
                document to save instead of the active one.
        """
        data = with_document({"file_path": file_path}, document)
        response = await revit_post("/save_document/", data, ctx)
        return format_response(response)

    @mcp.tool()
    async def sync_with_central(
        ctx: Context,
        comment: str = "",
        compact: bool = False,
        relinquish_all: bool = True,
        document: Optional[str] = None,
    ) -> str:
        """Synchronize a workshared document with central.

        Only works with workshared (central model) documents. For non-workshared
        documents, use save_document instead.

        Args:
            comment: Sync comment visible in the worksharing log.
            compact: If True, compact the central model during sync.
            relinquish_all: If True (default), relinquish all borrowed elements
                           and worksets after sync.
            document: Optional title/path of a background (or other open)
                document to sync instead of the active one.
        """
        data = {
            "comment": comment,
            "compact": compact,
            "relinquish_all": relinquish_all,
        }
        data = with_document(data, document)
        response = await revit_post("/sync_with_central/", data, ctx, timeout=120.0)
        return format_response(response)
