# -*- coding: UTF-8 -*-
"""
Document Management Module for Revit MCP
Handles opening, closing, saving documents and syncing with central.
"""

from pyrevit import routes, revit, DB
from Autodesk.Revit.UI import RevitCommandId, PostableCommand
import json
import logging
import os
import traceback

from utils import (
    resolve_document,
    find_open_document,
    iter_open_documents,
    describe_document,
    is_active_document,
    normalize_string,
    fix_mojibake_deep,
)

logger = logging.getLogger(__name__)


def register_document_routes(api):
    """Register all document management routes with the API."""

    @api.route("/open_document/", methods=["POST"])
    def open_document(uidoc, request):
        """
        Open a Revit document file.

        Expected payload:
        {
            "file_path": "C:\\path\\to\\file.rvt",
            "detach": false,
            "audit": false,
            "background": false
        }

        background=true opens the file without a window (Application.
        OpenDocumentFile): the user's active document and view stay as they
        are, and the agent addresses the file by passing "document" to the
        other routes.
        """
        try:
            data = (
                json.loads(request.data)
                if isinstance(request.data, str)
                else request.data
            )
            data = fix_mojibake_deep(data)
            file_path = data.get("file_path", "")
            detach = data.get("detach", False)
            audit = data.get("audit", False)
            background = data.get("background", False)

            if not file_path:
                return routes.make_response(
                    data={"error": "No file_path provided"}, status=400
                )

            # Get the Application object via pyRevit HOST_APP
            # (uidoc may be None when no document is open)
            uiapp = revit.HOST_APP.uiapp
            app = uiapp.Application

            # Convert string path to ModelPath
            model_path = DB.ModelPathUtils.ConvertUserVisiblePathToModelPath(
                file_path
            )

            # Build open options
            open_options = DB.OpenOptions()

            if detach:
                open_options.DetachFromCentralOption = (
                    DB.DetachFromCentralOption.DetachAndPreserveWorksets
                )

            if audit:
                open_options.Audit = True

            if background:
                return _open_in_background(
                    app, file_path, model_path, open_options, detach
                )

            logger.info(
                "Opening document: {} (detach={}, audit={})".format(
                    file_path, detach, audit
                )
            )

            # Use OpenAndActivateDocument on UIApplication
            # This handles UI-thread marshalling and worksharing dialogs
            # Third param: False = don't close the existing active document
            uiapp.OpenAndActivateDocument(
                model_path, open_options, False
            )

            # After opening, get the now-active document
            new_doc = revit.doc
            if new_doc:
                result = {
                    "status": "success",
                    "document_title": new_doc.Title if new_doc.Title else "Untitled",
                    "file_path": file_path,
                    "is_workshared": new_doc.IsWorkshared,
                }

                if detach:
                    result["detached"] = True
                    result["message"] = (
                        "Document opened detached from central model."
                    )
                elif new_doc.IsWorkshared:
                    result["message"] = (
                        "Workshared document opened. "
                        "A local copy has been created."
                    )
                else:
                    result["message"] = "Document opened successfully."
            else:
                result = {
                    "status": "success",
                    "message": "Open command sent. Document may still be loading.",
                    "file_path": file_path,
                }

            return routes.make_response(data=result)

        except Exception as e:
            error_tb = traceback.format_exc()
            inner = getattr(e, 'InnerException', None)
            inner_msg = str(inner) if inner else "None"
            logger.error(
                "Failed to open document: {}\n"
                "Inner exception: {}\n{}".format(
                    str(e), inner_msg, error_tb
                )
            )
            return routes.make_response(
                data={
                    "error": "Failed to open document: {}".format(str(e)),
                    "inner_exception": inner_msg,
                    "traceback": error_tb,
                    "file_path": data.get("file_path", "") if data else "",
                },
                status=500,
            )

    @api.route("/close_document/", methods=["POST"])
    def close_document(doc, request):
        """
        Close the active Revit document.

        Expected payload:
        {
            "save": false
        }
        """
        try:
            data = (
                json.loads(request.data)
                if isinstance(request.data, str)
                else request.data
            )
            save = data.get("save", False)

            doc, _doc_error = resolve_document(doc, request)
            if _doc_error:
                return _doc_error
            if not doc:
                return routes.make_response(
                    data={"error": "No active document to close"}, status=400
                )

            doc_title = doc.Title if doc.Title else "Untitled"

            if not is_active_document(doc):
                # Background (or inactive) documents can be closed directly
                # through the API - no UI command or dialog involved.
                if save and doc.IsWorkshared and not doc.IsDetached:
                    return routes.make_response(
                        data={
                            "error": "'{}' is workshared: call "
                            "sync_with_central first, then close with "
                            "save=false.".format(doc_title)
                        },
                        status=400,
                    )
                closed = doc.Close(bool(save))
                return routes.make_response(
                    data={
                        "status": "success" if closed else "error",
                        "message": "Document '{}' closed{}.".format(
                            doc_title, " (saved first)" if save else ""
                        )
                        if closed
                        else "Revit refused to close '{}'.".format(doc_title),
                        "document_title": doc_title,
                        "saved": bool(save),
                        "was_background": True,
                    }
                )

            logger.info(
                "Closing document: {} (save={})".format(doc_title, save)
            )

            if save:
                try:
                    doc.Save()
                except Exception as save_err:
                    logger.warning(
                        "Save before close failed: {}".format(str(save_err))
                    )

            # Use PostCommand to close the active document since
            # doc.Close() is not allowed on the active document from the API
            uiapp = revit.HOST_APP.uiapp
            close_cmd = RevitCommandId.LookupPostableCommandId(
                PostableCommand.Close
            )
            uiapp.PostCommand(close_cmd)

            return routes.make_response(
                data={
                    "status": "success",
                    "message": "Document '{}' close command sent{}.".format(
                        doc_title,
                        " (saved first)" if save else "",
                    ),
                    "document_title": doc_title,
                    "saved": save,
                    "note": "Revit may show a confirmation dialog if there "
                    "are unsaved changes.",
                }
            )

        except Exception as e:
            logger.error("Failed to close document: {}".format(str(e)))
            return routes.make_response(
                data={"error": "Failed to close document: {}".format(str(e))},
                status=500,
            )

    @api.route("/save_document/", methods=["POST"])
    def save_document(doc, request):
        """
        Save the active Revit document, optionally to a new path (Save As).

        Expected payload:
        {
            "file_path": null
        }

        If file_path is null/omitted, saves in place.
        If file_path is provided, performs Save As to that location.
        """
        try:
            data = (
                json.loads(request.data)
                if isinstance(request.data, str)
                else request.data
            )
            file_path = data.get("file_path", None)

            doc, _doc_error = resolve_document(doc, request)
            if _doc_error:
                return _doc_error
            if not doc:
                return routes.make_response(
                    data={"error": "No active document to save"}, status=400
                )

            doc_title = doc.Title if doc.Title else "Untitled"

            if file_path:
                # Save As
                logger.info(
                    "Saving document '{}' as: {}".format(doc_title, file_path)
                )
                save_as_options = DB.SaveAsOptions()
                save_as_options.OverwriteExistingFile = True

                # Workshared/detached docs require SaveAsCentral
                if doc.IsWorkshared:
                    ws_options = DB.WorksharingSaveAsOptions()
                    ws_options.SaveAsCentral = True
                    save_as_options.SetWorksharingOptions(ws_options)

                doc.SaveAs(file_path, save_as_options)

                return routes.make_response(
                    data={
                        "status": "success",
                        "message": "Document saved as '{}'.".format(file_path),
                        "document_title": doc_title,
                        "saved_path": file_path,
                        "save_type": "save_as",
                    }
                )
            else:
                # Save in place
                logger.info("Saving document: {}".format(doc_title))
                doc.Save()

                return routes.make_response(
                    data={
                        "status": "success",
                        "message": "Document '{}' saved.".format(doc_title),
                        "document_title": doc_title,
                        "save_type": "save",
                    }
                )

        except Exception as e:
            logger.error("Failed to save document: {}".format(str(e)))
            return routes.make_response(
                data={"error": "Failed to save document: {}".format(str(e))},
                status=500,
            )

    @api.route("/sync_with_central/", methods=["POST"])
    def sync_with_central(doc, request):
        """
        Synchronize the active workshared document with central.

        Expected payload:
        {
            "comment": "",
            "compact": false,
            "relinquish_all": true
        }
        """
        try:
            data = (
                json.loads(request.data)
                if isinstance(request.data, str)
                else request.data
            )
            comment = data.get("comment", "")
            compact = data.get("compact", False)
            relinquish_all = data.get("relinquish_all", True)

            doc, _doc_error = resolve_document(doc, request)
            if _doc_error:
                return _doc_error
            if not doc:
                return routes.make_response(
                    data={"error": "No active document"}, status=400
                )

            if not doc.IsWorkshared:
                return routes.make_response(
                    data={
                        "error": "Document is not workshared. "
                        "Use save_document instead."
                    },
                    status=400,
                )

            doc_title = doc.Title if doc.Title else "Untitled"

            logger.info(
                "Syncing '{}' with central (comment='{}', compact={})".format(
                    doc_title, comment, compact
                )
            )

            # Build transact options
            transact_options = DB.TransactWithCentralOptions()

            # Build sync options
            sync_options = DB.SynchronizeWithCentralOptions()
            sync_options.Comment = comment
            sync_options.Compact = compact

            if relinquish_all:
                relinquish_options = DB.RelinquishOptions(True)
                sync_options.SetRelinquishOptions(relinquish_options)

            # Perform sync
            doc.SynchronizeWithCentral(transact_options, sync_options)

            return routes.make_response(
                data={
                    "status": "success",
                    "message": "Document '{}' synchronized with central.".format(
                        doc_title
                    ),
                    "document_title": doc_title,
                    "comment": comment,
                    "compacted": compact,
                    "relinquished_all": relinquish_all,
                }
            )

        except Exception as e:
            logger.error(
                "Failed to sync with central: {}".format(str(e))
            )
            return routes.make_response(
                data={
                    "error": "Failed to sync with central: {}".format(str(e))
                },
                status=500,
            )

    @api.route("/list_documents/", methods=["GET", "POST"])
    def list_documents(uiapp):
        """List every document open in this Revit session.

        Includes background documents (opened without a window) and marks
        which one is active, i.e. shown to the user.

        The uiapp argument is what makes pyRevit Routes run this handler in
        the Revit API context (via an ExternalEvent). Without it the handler
        runs on the HTTP server thread, where reading app.Documents is unsafe
        and every document reports IsReadOnly=True.
        """
        try:
            docs = [describe_document(d) for d in iter_open_documents()]
            return routes.make_response(
                data={
                    "status": "success",
                    "documents": docs,
                    "count": len(docs),
                    "background_count": len(
                        [d for d in docs if d.get("is_background")]
                    ),
                }
            )
        except Exception as e:
            logger.error("Failed to list documents: {}".format(str(e)))
            return routes.make_response(
                data={"error": "Failed to list documents: {}".format(str(e))},
                status=500,
            )

    logger.info("Document management routes registered successfully")


def _default_local_path(central_path, username):
    """Where a background local copy of a central model is created."""
    base = os.path.splitext(os.path.basename(central_path))[0]
    folder = os.path.join(os.path.expanduser("~"), "Documents")
    if not os.path.isdir(folder):
        folder = os.path.expanduser("~")
    safe_user = "".join(c for c in (username or "user") if c.isalnum() or c in "-_.")
    path = os.path.join(folder, "{}_{}.rvt".format(base, safe_user or "user"))
    if os.path.exists(path):
        # Don't overwrite an existing local copy (it may hold unsynced work).
        import time

        path = os.path.join(
            folder,
            "{}_{}_{}.rvt".format(base, safe_user or "user", time.strftime("%Y%m%d-%H%M%S")),
        )
    return path


def _open_in_background(app, file_path, model_path, open_options, detach):
    """Open a document without a window and report how to address it."""
    already = find_open_document(file_path)
    if already is not None:
        return routes.make_response(
            data={
                "status": "success",
                "message": "Document is already open in this Revit session.",
                "document": describe_document(already),
                "document_title": normalize_string(already.Title),
            }
        )

    local_path = None
    # Never edit a central model directly: work on a local copy instead,
    # exactly what Revit's own "Create New Local" does.
    if not detach:
        try:
            info = DB.BasicFileInfo.Extract(file_path)
            is_central = bool(info.IsWorkshared and info.IsCentral)
        except Exception:
            is_central = False
        if is_central:
            local_path = _default_local_path(file_path, app.Username)
            DB.WorksharingUtils.CreateNewLocal(
                model_path,
                DB.ModelPathUtils.ConvertUserVisiblePathToModelPath(local_path),
            )
            model_path = DB.ModelPathUtils.ConvertUserVisiblePathToModelPath(
                local_path
            )

    try:
        open_options.SetOpenWorksetsConfiguration(
            DB.WorksetConfiguration(DB.WorksetConfigurationOption.OpenAllWorksets)
        )
    except Exception:
        pass  # not workshared / older API: default configuration

    logger.info("Opening in background: {}".format(file_path))
    new_doc = app.OpenDocumentFile(model_path, open_options)
    title = normalize_string(new_doc.Title)

    result = {
        "status": "success",
        "message": (
            u"Opened '{}' in the background (no window). Pass "
            u"document='{}' to other tools to work in it; the user's active "
            u"document is unchanged.".format(title, title)
        ),
        "document_title": title,
        "document": describe_document(new_doc),
        "file_path": file_path,
        "background": True,
    }
    if local_path:
        result["local_copy"] = local_path
        result["message"] += (
            u" A local copy was created from the central model; use "
            u"sync_with_central(document='{}') to publish changes.".format(title)
        )
    if detach:
        result["detached"] = True
    return routes.make_response(data=result)
