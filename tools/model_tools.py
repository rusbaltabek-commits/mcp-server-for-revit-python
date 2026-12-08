# -*- coding: utf-8 -*-
"""Model structure and hierarchy tools"""

from mcp.server.fastmcp import Context
from typing import Optional
from .utils import format_response, with_document


def register_model_tools(mcp, revit_get, revit_post=None):
    """Register model structure tools"""

    @mcp.tool()
    async def list_levels(document: Optional[str] = None, ctx: Context = None) -> str:
        """Get a list of all levels in the current Revit model

        Args:
            document: Optional title/path of another open Revit document (e.g. one
                opened with open_document(background=True)). Omit for the active one.
        """
        if document and revit_post is not None:
            response = await revit_post("/list_levels/", with_document({}, document), ctx)
        else:
            response = await revit_get("/list_levels/", ctx)
        return format_response(response)
