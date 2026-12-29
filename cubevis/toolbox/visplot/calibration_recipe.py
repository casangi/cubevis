"""calibration_recipe.py
========================
What visplot's Calibration drawer edits (stage A1b, 2026-12-29): the
*recipe* -- which tables, in which order, and how each is applied
(``applycal``'s interpolation, ``gainfield``, ``spwmap``, ``calwt``), kept
as a Cal Library (``cubevis.calibration.ApplySpec``).

The drawer edits a *draft*; **Plot** applies it (``Recipe.take``), as every
other selection is applied.  What is drawn is always the recipe last
applied.

No Bokeh and no CASA here: the plotter imports it for the drawer, and the
remote worker for :func:`describe` (the tables are checked where they are:
on the kernel's computer for a remote session).

Table paths are kept absolute where the data are read; Load Cal Library
takes relative ones from the file's folder, as CASA does.
"""
from __future__ import annotations

import dataclasses
import os
from typing import Any, List, Optional

#: the per-table settings a row of the drawer edits, and what each is
ROW_KEYS = ("tinterp", "finterp", "calwt", "fldmap", "spwmap")


class RecipeError(ValueError):
    """A change the recipe cannot take (said in the drawer)."""


def _spec_type():
    from cubevis.calibration import ApplySpec
    return ApplySpec


def _parse_int_list(text: str, what: str) -> Optional[list]:
    t = str(text or "").strip().strip("[]")
    if not t:
        return None
    try:
        return [int(x) for x in t.replace(" ", ",").split(",") if x != ""]
    except ValueError:
        raise RecipeError(f"{what}: numbers separated by commas (e.g. 0,0,1)") from None


def _parse_fldmap(text: str):
    """``applycal``'s ``gainfield``: '' (all), 'nearest', field names or
    numbers.  A list of numbers is kept as a list (the Cal Library's
    form), anything else as text."""
    t = str(text or "").strip()
    if not t:
        return None
    bits = [b.strip() for b in t.split(",") if b.strip()]
    if bits and all(b.isdigit() for b in bits):
        return [int(b) for b in bits]
    return t


def _show_list(v) -> str:
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return ",".join(str(i) for i in v)
    return str(v)


class Recipe:
    """The draft and the applied recipe of one plotter."""

    def __init__(self, spec=None) -> None:
        ApplySpec = _spec_type()
        self.draft = spec if spec is not None else ApplySpec(())
        self.applied = self.draft

    # ---- reading ----------------------------------------------------------------------------

    @property
    def pending(self) -> bool:
        """The draft differs from what is applied (Plot applies it)."""
        return self.draft.to_text() != self.applied.to_text()

    def text(self, which: str = "draft") -> str:
        spec = self.draft if which == "draft" else self.applied
        return spec.to_text()

    def rows(self) -> List[dict]:
        """The draft's entries as the drawer shows them (strings)."""
        out = []
        for i, e in enumerate(self.draft.entries):
            out.append({
                "index": i, "path": e.caltable, "name": e.name,
                "tinterp": e.tinterp or "", "finterp": e.finterp or "",
                "calwt": "" if e.calwt is None else ("true" if e.calwt else "false"),
                "fldmap": _show_list(e.fldmap), "spwmap": _show_list(e.spwmap),
                # selection keys and maps the rows do not edit: shown, kept
                "other": " ".join(f"{k}={getattr(e, k)!r}"
                                  for k in ("field", "spw", "intent", "obs")
                                  if getattr(e, k)) + "".join(
                    f" {k}={getattr(e, k)!r}" for k in ("antmap", "obsmap")
                    if getattr(e, k) is not None),
            })
        return out

    # ---- changing the draft -----------------------------------------------------------------

    def _set(self, entries) -> None:
        ApplySpec = _spec_type()
        self.draft = ApplySpec(tuple(entries), base=self.draft.base)

    def _index(self, i) -> int:
        try:
            i = int(i)
        except (TypeError, ValueError):
            raise RecipeError(f"no table {i!r}") from None
        if not 0 <= i < len(self.draft.entries):
            raise RecipeError(f"no table {i + 1}")
        return i

    def add(self, path: str) -> None:
        from cubevis.calibration import ApplyEntry
        p = str(path or "").strip()
        if not p:
            raise RecipeError("give the path of a calibration table")
        if any(os.path.normpath(e.caltable) == os.path.normpath(p) for e in self.draft.entries):
            raise RecipeError(f"{os.path.basename(p)} is already in the list")
        self._set(list(self.draft.entries) + [ApplyEntry(caltable=p)])

    def remove(self, i) -> None:
        i = self._index(i)
        entries = list(self.draft.entries)
        del entries[i]
        self._set(entries)

    def move(self, i, step: int) -> None:
        i = self._index(i)
        j = i + int(step)
        if not 0 <= j < len(self.draft.entries):
            return
        entries = list(self.draft.entries)
        entries[i], entries[j] = entries[j], entries[i]
        self._set(entries)

    def set(self, i, key: str, value: Any) -> None:
        """One setting of table *i* (``ROW_KEYS``), as the drawer sends it
        (text; '' is CASA's default)."""
        from cubevis.calibration._spec import FINTERP, TINTERP
        i = self._index(i)
        if key not in ROW_KEYS:
            raise RecipeError(f"{key} is not a setting of a table")
        v = "" if value is None else str(value).strip()
        if key == "tinterp":
            new = v or None
            if new is not None and new not in TINTERP:
                raise RecipeError(f"time interpolation: one of {', '.join(TINTERP)}")
        elif key == "finterp":
            new = v or None
            if new is not None and new not in FINTERP:
                raise RecipeError(f"frequency interpolation: one of {', '.join(FINTERP)}")
        elif key == "calwt":
            new = None if v == "" else (v.lower() in ("true", "1", "yes", "on"))
        elif key == "spwmap":
            new = _parse_int_list(v, "spwmap")
        else:
            new = _parse_fldmap(v)
        entries = list(self.draft.entries)
        entries[i] = dataclasses.replace(entries[i], **{key: new})
        self._set(entries)

    def set_text(self, text: str, base: str = "") -> None:
        """The draft from Cal Library *text* (Edit as text, Load)."""
        ApplySpec = _spec_type()
        try:
            spec = ApplySpec.from_text(str(text or ""), base=base)
        except ValueError as exc:
            raise RecipeError(str(exc)) from None
        # paths made absolute where they are read, so the rows and a
        # saved file say exactly which table
        self.draft = ApplySpec(tuple(dataclasses.replace(e, caltable=spec.table_path(e))
                                     for e in spec.entries), base="")

    def clear(self) -> None:
        self._set([])

    def revert(self) -> None:
        """The draft back to what is applied."""
        self.draft = self.applied

    def take(self) -> bool:
        """Plot: the draft becomes what is applied.  Returns whether that
        changed anything."""
        changed = self.pending
        self.applied = self.draft
        return changed


def describe(text: str) -> List[dict]:
    """Each table of Cal Library *text* checked where it is read
    (``ApplySpec.describe``), wire-safe: ``{"exists", "type", "spws",
    "antennas", "problems"}`` a table, in order."""
    ApplySpec = _spec_type()
    out = []
    for d in ApplySpec.from_text(text or "").describe():
        out.append({"exists": bool(d["exists"]), "type": d.get("type"),
                    "spws": [str(s) for s in (d.get("spws") or [])],
                    "nant": len(d.get("antennas") or []),
                    "problems": [str(p) for p in d.get("problems") or []]})
    return out


def read_text(path: str) -> tuple:
    """A Cal Library file: ``(text, folder)`` (relative tables are from
    its folder)."""
    p = os.path.abspath(os.path.expanduser(path))
    with open(p, encoding="utf-8") as f:
        return f.read(), os.path.dirname(p)


def write_text(path: str, text: str) -> str:
    p = os.path.abspath(os.path.expanduser(path))
    folder = os.path.dirname(p)
    if folder and not os.path.isdir(folder):
        raise RecipeError(f"no folder {folder}")
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p
