# -*- coding: UTF-8 -*-
"""
Status Module for Revit MCP
Handles API status and health check endpoints
"""

from pyrevit import routes
import logging

logger = logging.getLogger(__name__)


def _instance_info():
    """Identify this Revit process, so several running instances can be told
    apart (pyRevit gives each one its own Routes port: 48884, 48885, ...)."""
    info = {}
    try:
        from System.Diagnostics import Process

        info["process_id"] = Process.GetCurrentProcess().Id
    except Exception:
        pass
    try:
        from pyrevit import HOST_APP

        info["revit_version"] = str(HOST_APP.version)
        info["revit_build"] = str(HOST_APP.build)
    except Exception:
        pass
    try:
        from utils import iter_open_documents, normalize_string, has_open_window

        docs = list(iter_open_documents())
        info["open_documents"] = [normalize_string(d.Title) for d in docs]
        info["background_documents"] = [
            normalize_string(d.Title) for d in docs if not has_open_window(d)
        ]
    except Exception:
        pass
    return info


def register_status_routes(api):
    """Register all status-related routes with the API"""

    @api.route('/status/', methods=["GET"])
    def revit_status():
        """
        Health check endpoint that verifies Revit context availability

        Returns:
            dict: Health status with Revit document information
        """
        try:
            from pyrevit import revit

            doc = revit.doc
            if doc:
                data = {
                    "status": "active",
                    "health": "healthy",
                    "revit_available": True,
                    "document_title": doc.Title if doc.Title else "Untitled",
                    "api_name": "revit_mcp"
                }
                data.update(_instance_info())
                return routes.make_response(data=data)
            else:
                data = {
                    "status": "unhealthy",
                    "revit_available": False,
                    "error": "No active Revit document",
                    "api_name": "revit_mcp"
                }
                data.update(_instance_info())
                return routes.make_response(data=data, status=503)

        except Exception as e:
            logger.error("Health check failed:{}".format(str(e)))
            return routes.make_response(data={
                "status": "unhealthy",
                "revit_available": False,
                "error": str(e),
                "api_name": "revit_mcp"
            }, status=503)

    logger.info("Status routes registered successfully")
