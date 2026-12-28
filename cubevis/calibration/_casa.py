"""The CASA harness: calibration applied by CASA's own code (stage A0).

``mstransform`` with the Cal Library (``docallib=True``), on the
selection, into a scratch MS (``datacolumn="corrected"``: the calibrated
data land in its DATA column).  applycal's own code does the
interpolation, the field and window mapping and the flags of flagged
solutions, so what is shown is what ``applycal`` would write.  The result
is read back with visplot's arcae reader like any MS; no casatools call
reads it.

CASA 6.7 refuses some tables in a Cal Library line with no ``spwmap``
("incorrect data type unknown used for field spwmap": seen with a K
table, 2026-12-26), though the documented default is the identity; so
every line is written with its ``spwmap``, the identity over the MS's
windows when none was given.

Some tables cannot be applied that way.  A VLBA gain curve
(``EPowerCurve``) makes CASA's calibrater write a keyword to the MS it
reads, and ``mstransform`` opens that MS read-only ("Table::rwKeywordSet
cannot be used: ... is not writable", TL016B, 2026-12-26).  Then the
harness takes the selection out first (``mstransform``, DATA only, the
MS's own numbering), copies over the MS's subtables ``mstransform`` did
not carry (a VLBA MS's ``GAIN_CURVE``, which the gain curve needs), and
runs ``applycal`` with the same Cal Library on that scratch copy: the
calibrated data are then its CORRECTED_DATA.  The user's MS is still
only read.

casatasks is imported when a result is made, not before.

CASA 6.7 logs "Caltable ... is missing the following fields: scan
scanmap" at SEVERE for every table of a Cal Library, then applies it as
it should (every test against ``applycal`` passes with it).  Being
alarming and harmless, it is filtered out of CASA's log (console and file)
by the first result made (``casalog.filterMsg``, for the rest of the
Python session; nothing else is filtered).
"""
from __future__ import annotations

import os
import shutil
import time

from ._engine import CorrectedData, Selection

__all__ = ["CasaCalibrationEngine"]

#: CASA's message that is filtered out (see the module's docstring)
HARMLESS = "is missing the following fields: scan scanmap"
_filtered = False


def _filter_harmless() -> None:
    global _filtered
    if _filtered:
        return
    try:
        from casatasks import casalog
        casalog.filterMsg(HARMLESS)
    except Exception:                                               # noqa: BLE001
        pass
    _filtered = True


class CasaCalibrationEngine:
    """``CalibrationEngine`` running casatasks' ``mstransform`` (or, when a
    table needs it, ``applycal`` on a scratch copy of the selection).
    *via_copy*: always the second way (for tests)."""

    name = "CASA"

    def __init__(self, via_copy: bool = False) -> None:
        self.via_copy = bool(via_copy)

    def capabilities(self) -> set:
        return set()

    def corrected(self, vis: str, spec, selection: Selection, outputvis: str) -> CorrectedData:
        from casatasks import mstransform
        _filter_harmless()
        vis = os.path.abspath(os.path.expanduser(vis))
        out = os.path.abspath(outputvis)
        if out == vis or out.startswith(vis + os.sep):
            raise ValueError("calibration on the fly never writes the MS it reads")
        if not spec:
            raise ValueError("nothing to apply: the ApplySpec has no tables")
        problems = [f"{d['line']}: {p}" for d in spec.describe() for p in d["problems"]
                    if p == "no such table" or "BPOLY" in p]
        if problems:
            raise ValueError("cannot apply: " + "; ".join(problems))
        if os.path.exists(out):
            shutil.rmtree(out)
        callib = out + ".callib.txt"
        spec.with_identity_spwmap(_nspw(vis)).write(callib)
        t0 = time.time()
        column = "DATA"
        if not self.via_copy:
            mark = _log_size()
            try:
                ok = mstransform(vis=vis, outputvis=out, datacolumn="corrected", docallib=True,
                                 callib=callib, keepflags=True, reindex=False,
                                 **dict(selection.items()))
                if ok is False or not os.path.isdir(out):
                    raise RuntimeError(f"mstransform did not write {out} (see the CASA log)")
            except RuntimeError:
                if "is not writable" not in _log_since(mark):
                    raise
                column = self._via_copy(vis, out, callib, selection)
        else:
            column = self._via_copy(vis, out, callib, selection)
        return CorrectedData(path=out, datacolumn=column, selection=selection, engine=self.name,
                             seconds=time.time() - t0, made=time.time(), stamp=spec.stamp())

    @staticmethod
    def _via_copy(vis: str, out: str, callib: str, selection: Selection) -> str:
        """The selection copied out, the MS's other subtables beside it, and
        ``applycal`` run on the copy: returns the column holding the
        calibrated data."""
        from casatasks import applycal, mstransform
        if os.path.exists(out):
            shutil.rmtree(out)
        ok = mstransform(vis=vis, outputvis=out, datacolumn="data", keepflags=True,
                         reindex=False, **dict(selection.items()))
        if ok is False or not os.path.isdir(out):
            raise RuntimeError(f"mstransform did not copy the selection to {out}")
        _copy_subtables(vis, out)
        applycal(vis=out, docallib=True, callib=callib, applymode="calflag", flagbackup=False)
        return "CORRECTED_DATA"


def _nspw(vis: str) -> int:
    from casatools import table
    tb = table()
    tb.open(os.path.join(vis, "SPECTRAL_WINDOW"))
    try:
        return int(tb.nrows())
    finally:
        tb.close()


def _copy_subtables(vis: str, out: str) -> list:
    """The subtables of *vis* that *out* lacks, copied into it and named in
    its keywords (``GAIN_CURVE`` and the like); returns their names."""
    from casatools import table
    tb = table()
    tb.open(vis)
    try:
        theirs = {k: tb.getkeyword(k) for k in tb.keywordnames()}
    finally:
        tb.close()
    tb.open(out, nomodify=False)
    try:
        ours = set(tb.keywordnames())
        copied = []
        for k, v in theirs.items():
            if k in ours or not (isinstance(v, str) and v.startswith("Table: ")):
                continue
            src = v[len("Table: "):]
            if not os.path.isdir(src):
                continue
            dst = os.path.join(out, os.path.basename(src))
            if not os.path.exists(dst):
                shutil.copytree(src, dst)
            tb.putkeyword(k, "Table: " + dst)
            copied.append(k)
        return copied
    finally:
        tb.close()


def _log_size() -> int:
    try:
        from casatasks import casalog
        return os.path.getsize(casalog.logfile())
    except Exception:                                               # noqa: BLE001
        return 0


def _log_since(mark: int) -> str:
    """What CASA has logged since *mark* (``_log_size``)."""
    try:
        from casatasks import casalog
        with open(casalog.logfile(), encoding="utf-8", errors="replace") as f:
            f.seek(mark)
            return f.read()
    except Exception:                                               # noqa: BLE001
        return ""
