"""Saved views (V, 2026-12-31): a visplot view as a small JSON file.

A view is the ``visplot(...)`` arguments that reproduce what is on screen
(``plot_summary.reproducing_args``), with a header::

    {"format": "cubevis-visplot-view", "version": 1,
     "cubevis": "<version that wrote it>", "written": "<UTC time>",
     "args": {"ms": ..., "field": ..., ..., "panels": [{...}, {...}]}}

It is written three ways -- Save view... in the page, ``plotter.save_view()``
and ``viewfile=`` beside a ``plotfile=`` PNG -- and read two: ``view=`` when
the plotter is made, and Open view... in the page.

When made from a view, explicit arguments win: an argument counts as given
when its value differs from the parameter's default (as CASA's ``inp``
does, since the task layers pass every parameter through).  ``panels`` and
``grid_panel`` merge key by key, panel by panel.  A view holds the applied
Cal Library as text, so it does not depend on a ``.callib`` file.

JSON, not Python: reading a view never runs code from the file.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger(__name__)

FORMAT = "cubevis-visplot-view"
VERSION = 1
SUFFIX = ".view.json"
#: Where the data set is named in a view's arguments.
PATH_KEYS = ("vis", "ms", "ps")
#: Selection arguments dropped, with a message, when a view made on one data
#: set is opened on another and they do not fit it.
SELECTION_KEYS = ("field", "spw", "correlation", "antenna", "scan",
                  "timerange", "uvrange")
#: Merged key by key rather than replaced.
DICT_KEYS = ("grid_panel",)


class ViewError(ValueError):
    """A view file that cannot be used (not a view, or unreadable)."""


def _cubevis_version() -> str:
    try:
        from importlib.metadata import version
        return version("cubevis")
    except Exception:                                      # noqa: BLE001
        return "unknown"


def _jsonable(v):
    """Tuples to lists, numpy scalars to Python, recursively."""
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        try:
            return v.item()
        except Exception:                                  # noqa: BLE001
            pass
    return v


def view_dict(args: dict) -> dict:
    """The file's contents for *args* (``reproducing_args``)."""
    a = dict(args)
    for k in PATH_KEYS:
        if a.get(k):
            a[k] = os.path.abspath(os.path.expanduser(str(a[k])))
    return {"format": FORMAT, "version": VERSION, "cubevis": _cubevis_version(),
            "written": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "args": _jsonable(a)}


def default_path(data_path: Optional[str], beside: Optional[str] = None) -> str:
    """Where a view goes when no name is given: beside the PNG *beside*
    (its name, ``.view.json``), else named after the data set with the
    time, in the working directory."""
    import time
    if beside:
        p = Path(str(beside))
        return str(p.with_name(p.stem + SUFFIX).resolve())
    stem = os.path.basename(str(data_path or "visplot").rstrip("/"))
    for ext in (".ms", ".zarr", ".ps"):
        if stem.endswith(ext):
            stem = stem[: -len(ext)]
    return os.path.abspath(f"{stem}_{time.strftime('%Y%m%d-%H%M%S')}{SUFFIX}")


def with_suffix(path) -> str:
    """*path* ending in ``.view.json``, the name the saved-views browser
    lists by (it does not open files to find views): ``step-2`` becomes
    ``step-2.view.json``, ``step-2.json`` too (Darrell, 2027-01-02: a view
    saved as ``step-2`` was not listed)."""
    p = str(path)
    if p.endswith(SUFFIX):
        return p
    if p.endswith(".json"):
        p = p[:-len(".json")]
    return p + SUFFIX


def write_view(args: dict, path) -> str:
    """Write *args* as a view at *path* (a directory: a default name in
    it; a name not ending in ``.view.json`` gets it); returns the
    absolute path."""
    p = Path(os.path.expanduser(str(path)))
    if p.is_dir():
        p = p / Path(default_path(_data_path(args))).name
    else:
        p = Path(with_suffix(p))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(view_dict(args), indent=2) + "\n")
    return str(p.resolve())


def read_view(src) -> dict:
    """The arguments of the view *src*: a path, a file's dict, or the
    arguments dict itself.  A later format version is read with a warning
    (unknown arguments are reported when used)."""
    if isinstance(src, dict):
        d = src
    else:
        p = Path(os.path.expanduser(str(src)))
        try:
            d = json.loads(p.read_text())
        except FileNotFoundError:
            raise ViewError(f"view: no such file {p}") from None
        except (OSError, ValueError) as exc:
            raise ViewError(f"view: {p} is not a readable view ({exc})") from None
    if "args" not in d and "format" not in d:
        return dict(d)                                     # the arguments alone
    if d.get("format") != FORMAT or not isinstance(d.get("args"), dict):
        raise ViewError("view: not a visplot view (format "
                        f"{d.get('format')!r}; expected {FORMAT!r})")
    if int(d.get("version", 0) or 0) > VERSION:
        log.warning("view: written by a later cubevis (%s, format version %s); "
                    "arguments this version does not know are ignored",
                    d.get("cubevis"), d.get("version"))
    return dict(d["args"])


def describe(path) -> str:
    """A short label for the browser (V, 2027-01-01): the data set's name,
    the layout and the day it was written; ``""`` when *path* is not a
    readable view."""
    try:
        d = json.loads(Path(path).read_text())
        a = d["args"]
    except Exception:                                      # noqa: BLE001
        return ""
    parts = [os.path.basename(str(_data_path(a) or "").rstrip("/"))]
    if a.get("layout"):
        parts.append(str(a["layout"]))
    if d.get("written"):                  # stored in UTC; shown in local time
        try:
            t = _dt.datetime.strptime(str(d["written"]), "%Y-%m-%dT%H:%M:%SZ")
            parts.append(t.replace(tzinfo=_dt.timezone.utc).astimezone()
                         .strftime("%Y-%m-%d %H:%M"))
        except ValueError:
            parts.append(str(d["written"])[:10])
    return ", ".join(p for p in parts if p)


def _data_path(d: dict) -> Optional[str]:
    for k in PATH_KEYS:
        if d.get(k):
            return os.path.abspath(os.path.expanduser(str(d[k])))
    return None


def merge(view_args: dict, given: dict, known: set) -> tuple:
    """``(kwargs, notes)``: *view_args* with *given* (the explicit
    arguments) on top.

    *known* is the constructor's parameter names: a view argument outside
    it (from a later cubevis) is dropped with a note.  ``panels`` merges
    entry by entry and key by key; ``grid_panel`` key by key.  A data set
    given explicitly replaces the view's (and its path key); the view's
    selection then stays, to be dropped by the caller where it does not fit
    (``retry_without_selection``)."""
    notes = []
    va = {}
    for k, v in view_args.items():
        if k in known:
            va[k] = v
        else:
            notes.append(f"view: argument {k!r} unknown to this cubevis, ignored")
    out = dict(va)
    if any(given.get(k) for k in PATH_KEYS):
        for k in PATH_KEYS:
            out.pop(k, None)
    for k, v in given.items():
        if k == "panels" and isinstance(v, (list, tuple)) and isinstance(out.get("panels"), list):
            merged = [dict(p) if isinstance(p, dict) else p for p in out["panels"]]
            for i, p in enumerate(v):
                if p is None:
                    continue
                if i < len(merged) and isinstance(merged[i], dict):
                    merged[i] = dict(merged[i], **p)
                elif i < len(merged):
                    merged[i] = dict(p)
                else:
                    merged.append(dict(p))
            out["panels"] = merged
        elif k in DICT_KEYS and isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = dict(out[k], **v)
        else:
            out[k] = v
    return out, notes


def other_data_set(view_args: dict, given: dict) -> bool:
    """Whether *given* names a data set other than the view's."""
    g, v = _data_path(given), _data_path(view_args)
    return bool(g and v and os.path.realpath(g) != os.path.realpath(v))


def view_selection(view_args: dict, given: dict) -> list:
    """The selection arguments that came from the view (not given)."""
    return [k for k in SELECTION_KEYS if view_args.get(k) and k not in given]
