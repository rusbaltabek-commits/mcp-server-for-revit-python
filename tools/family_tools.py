# -*- coding: utf-8 -*-
"""Family and placement tools"""

from mcp.server.fastmcp import Context
from typing import Dict, Any, Optional
from .utils import format_response, with_document


def register_family_tools(mcp, revit_get, revit_post):
    """Register family-related tools"""

    @mcp.tool()
    async def place_family(
        family_name: str,
        type_name: str = None,
        x: float = 0.0,
        y: float = 0.0,
        z: float = 0.0,
        rotation: float = 0.0,
        level_name: str = None,
        properties: Dict[str, Any] = None,
        document: Optional[str] = None,
        ctx: Context = None,
    ) -> str:
        """Place a family instance at a specified location in the Revit model

        Args:
            document: Optional title/path of another open Revit document (e.g. one
                opened with open_document(background=True)). Omit for the active one.
        """
        data = {
            "family_name": family_name,
            "type_name": type_name,
            "location": {"x": x, "y": y, "z": z},
            "rotation": rotation,
            "level_name": level_name,
            "properties": properties or {},
        }
        response = await revit_post("/place_family/", with_document(data, document), ctx)
        return format_response(response)

    @mcp.tool()
    async def list_families(
        contains: str = None,
        limit: int = 50,
        document: Optional[str] = None,
        ctx: Context = None,
    ) -> str:
        """
        Get a flat list of available family types in the current Revit model.
        Use `contains` to filter by a substring of the family or type name (case-insensitive).

        document: Optional title/path of another open Revit document (e.g. one
            opened with open_document(background=True)). Omit for the active one.
        """
        data = {"limit": limit}
        if contains:
            data["contains"] = contains
        result = await revit_post("/list_families/", with_document(data, document), ctx)
        return format_response(result)

    @mcp.tool()
    async def list_family_categories(
        document: Optional[str] = None, ctx: Context = None
    ) -> str:
        """Get a list of all family categories in the current Revit model

        Args:
            document: Optional title/path of another open Revit document (e.g. one
                opened with open_document(background=True)). Omit for the active one.
        """
        if document:
            response = await revit_post(
                "/list_family_categories/", with_document({}, document), ctx
            )
        else:
            response = await revit_get("/list_family_categories/", ctx)
        return format_response(response)
