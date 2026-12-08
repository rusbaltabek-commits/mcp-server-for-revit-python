# -*- coding: utf-8 -*-
"""Status and model information tools"""

from mcp.server.fastmcp import Context
from typing import Optional
from .utils import format_response, with_document


def register_status_tools(mcp, revit_get, revit_post=None):
    """Register status-related tools"""

    @mcp.tool()
    async def get_revit_status(ctx: Context) -> str:
        """Check if the Revit MCP API is active and responding"""
        response = await revit_get("/status/", ctx, timeout=10.0)
        return format_response(response)

    @mcp.tool()
    async def get_revit_model_info(
        ctx: Context, document: Optional[str] = None
    ) -> str:
        """Get comprehensive information about the current Revit model

        Args:
            document: Optional title/path of another open Revit document (e.g. one
                opened with open_document(background=True)). Omit for the active one.
        """
        if document and revit_post is not None:
            response = await revit_post(
                "/model_info/", with_document({}, document), ctx
            )
        else:
            response = await revit_get("/model_info/", ctx)
        return format_response(response)
