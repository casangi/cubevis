"""Tell an MSv2 measurement set from an MSv4 / Processing Set on disk.

Used by ``vis=`` (the CASA-style name for the data argument), which
accepts either format: the plotter calls :func:`detect_data_format` on
the path and opens it as ``ms=`` or ``ps=`` would.  With a remote kernel
the same function runs on the kernel's host (``VisplotRemoteBackend``
with ``backend_kind="auto"``), where the path is.

What is looked at -- only the top directory, nothing is opened:

* **MSv2**: a casacore table directory (``table.dat``) whose
  ``table.info`` says ``Type = Measurement Set``.  A casacore table of
  another type (a calibration table, an image) is refused with its type.
  A table without ``table.info`` is accepted when it has the ``ANTENNA``
  and ``SPECTRAL_WINDOW`` sub-tables every MS has.
* **MSv4**: a Zarr group -- ``zarr.json`` (Zarr v3) or ``.zgroup`` /
  ``.zmetadata`` (Zarr v2) at the top.

Anything else (a missing path, a plain file such as a ``.tar.gz``, a
directory that is neither) raises with a message saying what was found
and what is accepted.  A calibration table given to ``vis=`` is refused
with a pointer to ``calplot``.

Calibration tables (calplot's ``caltable=``, slice C1b, 2026-12-17):
:func:`check_caltable` accepts a casacore table whose ``table.info``
says ``Type = Calibration`` (its ``SubType``, such as ``G Jones``, is
the table's type), or a Zarr store (a tree written by
``cubevis.xarray.caltab``; the reader says whether it is one), and
refuses a measurement set with a pointer to ``visplot``.
"""
from __future__ import annotations

import os

MSV2 = "msv2"
MSV4 = "msv4"
#: :func:`check_caltable`'s kinds: a CASA calibration table, a Zarr store
CALTABLE = "caltable"
CALZARR = "zarr"

_ZARR_MARKERS = ("zarr.json", ".zgroup", ".zmetadata")
_ARCHIVE_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".zip", ".tar.bz2", ".tar.xz")


def _table_info(path: str) -> dict:
    """``Type`` and ``SubType`` of a casacore table's ``table.info``
    (lower-case keys ``type``, ``subtype``; empty if there is none)."""
    out = {}
    try:
        with open(os.path.join(path, "table.info"), encoding="utf-8",
                  errors="replace") as f:
            for line in f:
                key, eq, value = line.partition("=")
                key = key.strip().lower()
                if eq and key in ("type", "subtype") and key not in out:
                    out[key] = value.strip()
    except OSError:
        return {}
    return out


def _table_type(path: str) -> str | None:
    """The ``Type = ...`` line of a casacore table's ``table.info``."""
    return _table_info(path).get("type")


def caltable_type(path: str) -> str | None:
    """The type of the calibration table at *path* as ``table.info``
    gives it (``"G Jones"``, ``"Fringe Jones"``, ...; ``""`` if it says
    none), or None if *path* is not a casacore calibration table."""
    p = os.path.expanduser(str(path)).rstrip("/") or "/"
    if not os.path.isfile(os.path.join(p, "table.dat")):
        return None
    info = _table_info(p)
    if (info.get("type") or "").lower() != "calibration":
        return None
    return info.get("subtype") or ""


def check_caltable(path: str, arg: str = "caltable") -> str:
    """Check that *path* is something calplot opens; return its kind,
    :data:`CALTABLE` (a CASA calibration table) or :data:`CALZARR` (a Zarr
    store, which the reader checks further).

    Raises ``FileNotFoundError`` for a missing path and ``ValueError``
    otherwise, saying what was found: an archive, a plain file, a
    measurement set (use visplot), a casacore table of another type."""
    if not path:
        raise ValueError(f"{arg}= is empty: give the path of a calibration table")
    p = os.path.expanduser(str(path)).rstrip("/") or "/"
    if not os.path.exists(p):
        raise FileNotFoundError(f"{arg}={path!r}: no such file or directory")
    if not os.path.isdir(p):
        if p.lower().endswith(_ARCHIVE_SUFFIXES):
            raise ValueError(
                f"{arg}={path!r} is an archive; unpack it first (for example "
                f"`tar -xzf {os.path.basename(p)}`) and give a table it contains")
        raise ValueError(f"{arg}={path!r} is a file; a calibration table is a directory")
    if os.path.isfile(os.path.join(p, "table.dat")):
        if caltable_type(p) is not None:
            return CALTABLE
        ttype = _table_type(p)
        if ttype and ttype.lower().replace(" ", "") == "measurementset":
            raise ValueError(f"{arg}={path!r} is a measurement set; plot it with "
                             f"visplot(vis={path!r})")
        raise ValueError(f"{arg}={path!r} is a casacore table of type {ttype or 'unknown'!r}, "
                         "not a calibration table")
    if any(os.path.exists(os.path.join(p, m)) for m in _ZARR_MARKERS):
        return CALZARR
    raise ValueError(f"{arg}={path!r} is a directory but not a calibration table "
                     "(no table.dat) nor a Zarr store")


def detect_data_format(path: str) -> str:
    """Return ``"msv2"`` or ``"msv4"`` for the data at *path*.

    Raises ``FileNotFoundError`` when *path* does not exist and
    ``ValueError`` when it is not a measurement set of either format.
    """
    if not path:
        raise ValueError("vis= is empty: give the path of an MSv2 "
                         "measurement set or an MSv4 / Processing Set")
    p = os.path.expanduser(str(path)).rstrip("/") or "/"
    if not os.path.exists(p):
        raise FileNotFoundError(f"vis={path!r}: no such file or directory")
    if not os.path.isdir(p):
        if p.lower().endswith(_ARCHIVE_SUFFIXES):
            raise ValueError(
                f"vis={path!r} is an archive; unpack it first (for example "
                f"`tar -xzf {os.path.basename(p)}`) and give the directory "
                "it contains")
        raise ValueError(
            f"vis={path!r} is a file; a measurement set is a directory "
            "(MSv2: a casacore table; MSv4: a Zarr store)")
    if os.path.isfile(os.path.join(p, "table.dat")):
        ttype = _table_type(p)
        if ttype is None:
            if all(os.path.isdir(os.path.join(p, sub))
                   for sub in ("ANTENNA", "SPECTRAL_WINDOW")):
                return MSV2
            raise ValueError(
                f"vis={path!r} is a casacore table but not a measurement "
                "set (no table.info, no ANTENNA / SPECTRAL_WINDOW sub-tables)")
        if ttype.lower().replace(" ", "") == "measurementset":
            return MSV2
        if ttype.lower() == "calibration":
            sub = _table_info(p).get("subtype") or "calibration"
            raise ValueError(
                f"vis={path!r} is a calibration table ({sub}), not a measurement "
                f"set; plot it with calplot(caltable={path!r})")
        raise ValueError(
            f"vis={path!r} is a casacore table of type {ttype!r}, not a "
            "measurement set")
    if any(os.path.exists(os.path.join(p, m)) for m in _ZARR_MARKERS):
        return MSV4
    raise ValueError(
        f"vis={path!r} is a directory but neither an MSv2 measurement set "
        "(no table.dat) nor an MSv4 / Processing Set (no zarr.json, "
        ".zgroup or .zmetadata)")


def resolve_data_args(vis, ms, ps) -> tuple[str, str]:
    """Check that exactly one of *vis*, *ms*, *ps* is given.

    Returns ``(kind, path)`` with *kind* ``"vis"``, ``"ms"`` or ``"ps"``;
    the caller still has to detect the format of a ``"vis"`` path (on the
    kernel's host when the data are remote).
    """
    given = [(k, v) for k, v in (("vis", vis), ("ms", ms), ("ps", ps))
             if v is not None and v != ""]
    if len(given) > 1:
        names = " and ".join(f"{k}=" for k, _ in given)
        raise ValueError(
            f"Give only one of vis=, ms= or ps= (got {names}). vis= takes "
            "either format; ms= is MSv2, ps= is MSv4 / Processing Set.")
    if not given:
        raise ValueError("One of vis=, ms= or ps= must be supplied (vis= "
                         "takes either an MSv2 or an MSv4 path).")
    return given[0]
