# -*- coding: utf-8 -*-
"""View-related tools for capturing and listing Revit views"""

from mcp.server.fastmcp import Context
from typing import Optional
from .utils import format_response, with_document


def register_view_tools(mcp, revit_get, revit_post, revit_image):
    """Register view-related tools"""

    @mcp.tool()
    async def get_revit_view(
        view_name: str, document: Optional[str] = None, ctx: Context = None
    ):
        """Export a specific Revit view as an image

        Args:
            view_name: Name of the view to export.
            document: Optional title/path of another open Revit document (e.g. one
                opened with open_document(background=True)). Omit for the active one.
        """
        if document:
            return await revit_image(
                f"/get_view/{view_name}", ctx, data=with_document({}, document)
            )
        return await revit_image(f"/get_view/{view_name}", ctx)

    @mcp.tool()
    async def list_revit_views(
        document: Optional[str] = None, ctx: Context = None
    ) -> str:
        """Get a list of all exportable views in the current Revit model

        Args:
            document: Optional title/path of another open Revit document (e.g. one
                opened with open_document(background=True)). Omit for the active one.
        """
        if document:
            response = await revit_post("/list_views/", with_document({}, document), ctx)
        else:
            response = await revit_get("/list_views/", ctx)
        return format_response(response)

    @mcp.tool()
    async def get_current_view_info(
        view_name: Optional[str] = None,
        document: Optional[str] = None,
        ctx: Context = None,
    ) -> str:
        """
        Get detailed information about the currently active view in Revit.

        Returns comprehensive information including:
        - View name, type, and ID
        - Scale and detail level
        - Crop box status
        - View family type
        - View discipline
        - Template status

        Args:
            view_name: Describe this named view instead of the active one.
                Required for a background document (it has no active view).
            document: Optional title/path of another open Revit document (e.g. one
                opened with open_document(background=True)). Omit for the active one.
        """
        if ctx:
            await ctx.info("Getting current view information...")
        if view_name or document:
            data = {"view_name": view_name} if view_name else {}
            response = await revit_post(
                "/current_view_info/", with_document(data, document), ctx
            )
        else:
            response = await revit_get("/current_view_info/", ctx)
        return format_response(response)

    @mcp.tool()
    async def get_current_view_elements(
        limit: int = 5000,
        include_levels: bool = False,
        include_location: bool = False,
        view_name: Optional[str] = None,
        document: Optional[str] = None,
        ctx: Context = None,
    ) -> str:
        """
        Get elements visible in the currently active view in Revit.

        Returns per element: element_id, name, category, category_id.
        Also returns category_counts (always for ALL elements, even if truncated).

        If the response contains truncated=true, not all elements were returned.
        Check total_elements vs returned_elements and increase limit if needed.

        Args:
            limit: Maximum number of elements to return (default 5000).
            include_levels: Include level name and level_id per element. Default false.
            include_location: Include location geometry (point or curve). Default false.
            view_name: Use this named view instead of the active one.
                Required for a background document (it has no active view).
            document: Optional title/path of another open Revit document (e.g. one
                opened with open_document(background=True)). Omit for the active one.
        """
        if ctx:
            await ctx.info("Getting elements in current view...")
        data = {
            "limit": limit,
            "include_levels": include_levels,
            "include_location": include_location,
        }
        if view_name:
            data["view_name"] = view_name
        response = await revit_post(
            "/current_view_elements/", with_document(data, document), ctx
        )
        return format_response(response)
