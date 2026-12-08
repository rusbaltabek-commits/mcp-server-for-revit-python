# -*- coding: utf-8 -*-
from pyrevit import DB
import System
import traceback
import logging

logger = logging.getLogger(__name__)


def normalize_string(text):
    """Safely normalize string values, always returning a unicode string.

    In IronPython 2, calling str() on a .NET System.String that contains
    non-ASCII characters (e.g. accented letters) produces a byte string
    encoded with the system default codec.  The pyRevit Routes JSON encoder
    then fails with 'unknown codec can't decode byte 0xNN'.

    By returning unicode we guarantee the JSON serialiser receives a proper
    text object regardless of the locale of the Revit model.
    """
    if text is None:
        return u"Unnamed"
    # Already a unicode string (normal case for .NET System.String in IronPython)
    if isinstance(text, unicode):
        return text.strip()
    # Byte string — decode with a permissive fallback
    if isinstance(text, str):
        try:
            return text.decode("utf-8").strip()
        except (UnicodeDecodeError, AttributeError):
            return text.decode("latin-1").strip()
    # Any other type (.NET object, int, etc.) — convert via unicode()
    try:
        return unicode(text).strip()
    except Exception:
        return u"Unnamed"


def feet_to_meters(value):
    """Convert a length from Revit's internal units (decimal feet) to meters.

    Revit 2021+ exposes DB.UnitTypeId.Meters; older versions only have the
    deprecated DB.DisplayUnitType.DUT_METERS. Try the modern API first and
    fall back for compatibility with pre-2021 Revit.
    """
    try:
        return DB.UnitUtils.ConvertFromInternalUnits(value, DB.UnitTypeId.Meters)
    except AttributeError:
        return DB.UnitUtils.ConvertFromInternalUnits(value, DB.DisplayUnitType.DUT_METERS)


def to_param_string(value):
    """Safely coerce a value for a String-storage Revit parameter.

    Calling str() on a Python 2 unicode object that contains non-ASCII
    characters (e.g. Cyrillic) corrupts it under IronPython 2 - the string
    encoder in place_family/modify_element/creation callers must pass
    unicode straight through instead of re-wrapping it in str().
    """
    if isinstance(value, unicode):
        return value
    if isinstance(value, str):
        return normalize_string(value)
    return unicode(value)


def fix_mojibake(value):
    """Reverse UTF-8-bytes-decoded-as-Latin-1 corruption in incoming POST
    JSON bodies.

    Confirmed via diagnostics: this pyRevit Routes install's HTTP/JSON layer
    decodes the request body as Latin-1 instead of UTF-8, so every non-ASCII
    UTF-8 byte pair becomes two separate Latin-1 codepoints (e.g. Cyrillic
    "Т" sent as bytes D0 A2 arrives as the two characters U+00D0 U+00A2
    instead of U+0422). Re-encoding as Latin-1 recovers the original UTF-8
    bytes, which can then be decoded correctly. This is a safe no-op for
    plain ASCII text and falls back to the original value if the round-trip
    isn't valid (i.e. the text wasn't actually mangled this way).
    """
    if not isinstance(value, unicode):
        return value
    try:
        return value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value


def fix_mojibake_deep(value):
    """Recursively apply fix_mojibake() through a parsed JSON structure."""
    if isinstance(value, dict):
        return dict(
            (fix_mojibake_deep(k), fix_mojibake_deep(v)) for k, v in value.items()
        )
    if isinstance(value, list):
        return [fix_mojibake_deep(v) for v in value]
    if isinstance(value, unicode):
        return fix_mojibake(value)
    return value


def meters_to_feet(value):
    """Convert a length from meters to Revit's internal units (decimal feet).

    Counterpart to feet_to_meters, used when accepting coordinates/dimensions
    from callers who think in meters (matches the architect-focused units
    already used elsewhere, e.g. list_levels).
    """
    try:
        return DB.UnitUtils.ConvertToInternalUnits(value, DB.UnitTypeId.Meters)
    except AttributeError:
        return DB.UnitUtils.ConvertToInternalUnits(value, DB.DisplayUnitType.DUT_METERS)


def make_element_id(value):
    """Build a DB.ElementId from a plain int/long, tolerant of Revit's API
    version differences.

    Newer Revit API (2024+) gives ElementId multiple constructor overloads
    (BuiltInParameter, BuiltInCategory, Int64), and IronPython can't always
    resolve a bare Python int against them ("Multiple targets could match").
    Casting explicitly to System.Int64 disambiguates it; older API versions
    accept the same cast without issue.
    """
    return DB.ElementId(System.Int64(int(value)))


def element_id_value(element_id):
    """Get the integer value from an ElementId.

    Revit 2025+ uses .Value (int64), older versions use .IntegerValue (int32).
    Revit 2026 removed .IntegerValue entirely.
    """
    try:
        return int(element_id.Value)
    except AttributeError:
        return int(element_id.IntegerValue)


def get_element_name(element):
    """
    Get the name of a Revit element.
    Useful for both FamilySymbol and other elements.
    """
    try:
        return element.Name
    except AttributeError:
        return DB.Element.Name.__get__(element)


def find_family_symbol_safely(doc, target_family_name, target_type_name=None):
    """
    Safely find a family symbol by name
    """
    try:
        collector = DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)

        for symbol in collector:
            if symbol.Family.Name == target_family_name:
                if not target_type_name or symbol.Name == target_type_name:
                    return symbol
        return None
    except Exception as e:
        logger.error("Error finding family symbol: %s", str(e))
        return None


# ---------------------------------------------------------------------------
# Target document resolution (background / non-active documents)
# ---------------------------------------------------------------------------
#
# Every route receives the *active* document from pyRevit. A caller may
# instead name another document that is open in the same Revit session -
# typically one opened in the background (no window) with
# open_document(background=True) - by sending {"document": "<title or path>"}
# in the POST body. resolve_document() swaps the target in, so the user can
# keep working in their active model while the agent edits a different file.


def _payload_from_request(request):
    """Best-effort parse of a request body into a dict (never raises)."""
    try:
        if request is None:
            return {}
        data = getattr(request, "data", None)
        if not data:
            return {}
        if isinstance(data, (str, unicode)):
            import json

            data = json.loads(data)
        if isinstance(data, dict):
            return fix_mojibake_deep(data)
    except Exception:
        pass
    return {}


def _strip_ext(name):
    lowered = name.lower()
    for ext in (".rvt", ".rfa", ".rte", ".rft"):
        if lowered.endswith(ext):
            return name[: -len(ext)]
    return name


def _doc_keys(d):
    """All lower-cased names a document can be addressed by."""
    import os

    keys = set()
    try:
        title = normalize_string(d.Title)
        keys.add(title.lower())
        keys.add(_strip_ext(title).lower())
    except Exception:
        pass
    try:
        path = d.PathName
        if path:
            path = normalize_string(path)
            keys.add(path.lower())
            base = os.path.basename(path)
            keys.add(base.lower())
            keys.add(_strip_ext(base).lower())
    except Exception:
        pass
    return keys


def get_host_app():
    """Return (uiapp, app) for the running Revit session."""
    from pyrevit import HOST_APP

    uiapp = HOST_APP.uiapp
    return uiapp, uiapp.Application


def get_active_document():
    """The document shown in the active Revit window, or None."""
    try:
        uiapp, _ = get_host_app()
        uidoc = uiapp.ActiveUIDocument
        return uidoc.Document if uidoc else None
    except Exception:
        return None


def is_active_document(d):
    active = get_active_document()
    try:
        return bool(active is not None and d is not None and active.Equals(d))
    except Exception:
        return False


def has_open_window(d):
    """True if the document has at least one view window open in the UI."""
    try:
        from Autodesk.Revit.UI import UIDocument

        return UIDocument(d).GetOpenUIViews().Count > 0
    except Exception:
        return is_active_document(d)


def iter_open_documents(include_links=False):
    """Yield every document open in this Revit session."""
    _, app = get_host_app()
    for d in app.Documents:
        try:
            if d.IsLinked and not include_links:
                continue
        except Exception:
            pass
        yield d


def describe_document(d):
    """JSON-safe summary of an open document."""
    info = {"title": normalize_string(d.Title)}
    try:
        info["path"] = normalize_string(d.PathName) if d.PathName else None
    except Exception:
        info["path"] = None
    info["is_active"] = is_active_document(d)
    info["has_window"] = has_open_window(d)
    info["is_background"] = not info["has_window"]
    for attr, key in (
        ("IsFamilyDocument", "is_family"),
        ("IsWorkshared", "is_workshared"),
        ("IsModified", "is_modified"),
        ("IsReadOnly", "is_read_only"),
    ):
        try:
            info[key] = bool(getattr(d, attr))
        except Exception:
            pass
    return info


def find_open_document(name):
    """Find an open (non-linked) document by title, file name or full path."""
    if not name:
        return None
    wanted = normalize_string(fix_mojibake(name)).lower()
    wanted_variants = set([wanted, _strip_ext(wanted)])
    for d in iter_open_documents():
        if _doc_keys(d) & wanted_variants:
            return d
    return None


def resolve_document(doc, request=None, document=None):
    """Pick the document a route should operate on.

    Args:
        doc: the active document pyRevit injected into the route (may be None).
        request: the route's request; its JSON body may carry "document".
        document: explicit document name, overrides the request body.

    Returns:
        (target_doc, error_response). error_response is a ready-to-return
        routes response when the named document is not open, else None.
        With no document named, the active document is returned unchanged.
    """
    if document is None:
        document = _payload_from_request(request).get("document")
    if not document:
        return doc, None

    target = find_open_document(document)
    if target is not None:
        return target, None

    from pyrevit import routes

    try:
        open_docs = [describe_document(d) for d in iter_open_documents()]
    except Exception:
        open_docs = []
    return None, routes.make_response(
        data={
            "error": u"Document '{}' is not open in this Revit session. "
            u"Open it first with open_document(background=True).".format(
                normalize_string(document)
            ),
            "open_documents": open_docs,
        },
        status=404,
    )


def find_view_by_name(doc, view_name):
    """Find a non-template view by its name in the given document."""
    if not view_name:
        return None
    wanted = normalize_string(fix_mojibake(view_name))
    for v in DB.FilteredElementCollector(doc).OfClass(DB.View).ToElements():
        try:
            if getattr(v, "IsTemplate", False):
                continue
            if normalize_string(get_element_name(v)) == wanted:
                return v
        except Exception:
            continue
    return None


def resolve_view(doc, view_name=None, uidoc=None):
    """Return (view, error_message) for routes that work on "the current view".

    A named view always wins. Otherwise the active view is used, which only
    exists for the document shown in the active window - a background document
    has no current view, so a view_name is required for it.
    """
    if view_name:
        v = find_view_by_name(doc, view_name)
        if v is None:
            return None, u"View '{}' not found in document '{}'".format(
                normalize_string(view_name), normalize_string(doc.Title)
            )
        return v, None
    if is_active_document(doc):
        try:
            if uidoc is not None and uidoc.Document.Equals(doc):
                return uidoc.ActiveView, None
        except Exception:
            pass
        try:
            return doc.ActiveView, None
        except Exception:
            pass
    return None, (
        u"Document '{}' is not the active document, so it has no current "
        u"view. Pass view_name to choose a view.".format(normalize_string(doc.Title))
    )
