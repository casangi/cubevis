"""What calibration to apply, independent of CASA (stage A0).

``ApplySpec`` is an ordered list of ``ApplyEntry`` -- one line of CASA's
Cal Library each: a calibration table, the data it applies to, how its
solutions are interpolated and mapped.  It reads and writes Cal Library
text, so a pipeline's callib file is taken as it is, and it can be made
from ``applycal``'s arguments (``from_applycal``).  ``describe()`` checks
it against the tables (with ``calplot``'s reader: arcae, no casatools)
before anything is run.

The Cal Library's rules (CASA Docs, "Cal Library syntax"):

* one entry a line, ``key=value`` pairs separated by spaces; ``caltable``
  is required; a ``#`` that starts a line makes it a comment (no
  comments after text); blank lines are ignored;
* selection keys choose the data a line applies to: ``field``, ``spw``,
  ``intent``, ``obs`` (strings, '' = all);
* ``tinterp`` ('linear' default, 'nearest'), ``finterp`` ('linear'
  default, 'nearest', 'cubic', 'spline'), ``calwt`` (True default; the
  first line of a table sets it for all of that table's lines);
* mapping keys choose the solutions used: ``spwmap``, ``antmap``,
  ``obsmap`` (lists), ``fldmap`` (a list, 'nearest' or a field
  selection);
* a table may have several lines with different selections; for one
  selection the last matching line is used.
"""
from __future__ import annotations

import ast
import dataclasses
import os
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Union

__all__ = ["ApplyEntry", "ApplySpec", "TINTERP", "FINTERP"]

TINTERP = ("linear", "nearest")
FINTERP = ("linear", "nearest", "cubic", "spline")
_SELECT = ("field", "spw", "intent", "obs")
_MAPS = ("spwmap", "fldmap", "antmap", "obsmap")
#: the keys a line may have, in the order they are written
_KEYS = ("caltable",) + _SELECT + ("tinterp", "finterp", "calwt") + _MAPS


@dataclass(frozen=True)
class ApplyEntry:
    """One Cal Library line: *caltable* applied to the data the selection
    keys choose ('' = all), interpolated and mapped as given.  ``None``
    for an interpolation or a map means CASA's default (and is not
    written)."""
    caltable: str
    field: str = ""
    spw: str = ""
    intent: str = ""
    obs: str = ""
    tinterp: Optional[str] = None
    finterp: Optional[str] = None
    calwt: Optional[bool] = None
    spwmap: Optional[list] = None
    fldmap: Union[None, list, str] = None
    antmap: Optional[list] = None
    obsmap: Optional[list] = None

    def __post_init__(self):
        if not self.caltable:
            raise ValueError("a Cal Library entry needs caltable=")
        if self.tinterp is not None and self.tinterp not in TINTERP:
            raise ValueError(f"tinterp={self.tinterp!r}: one of {', '.join(TINTERP)}")
        if self.finterp is not None and self.finterp not in FINTERP:
            raise ValueError(f"finterp={self.finterp!r}: one of {', '.join(FINTERP)}")
        for k in ("spwmap", "antmap", "obsmap"):
            v = getattr(self, k)
            if v is not None:
                object.__setattr__(self, k, [int(i) for i in v])
        if isinstance(self.fldmap, (list, tuple)):
            object.__setattr__(self, "fldmap", [int(i) for i in self.fldmap])

    @property
    def name(self) -> str:
        return os.path.basename(os.path.normpath(self.caltable))

    def line(self) -> str:
        """The entry as a Cal Library line."""
        out = []
        for k in _KEYS:
            v = getattr(self, k)
            if k in _SELECT and v == "":
                continue
            if v is None:
                continue
            out.append(f"{k}={_lit(v)}")
        return " ".join(out)

    def applycal_interp(self) -> str:
        """``applycal``'s ``interp`` for this entry ('' when both default)."""
        t, f = self.tinterp, self.finterp
        if t is None and f is None:
            return ""
        return f"{t or 'linear'},{f or 'linear'}" if f else (t or "linear")

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in _KEYS}

    @classmethod
    def from_dict(cls, d: dict) -> "ApplyEntry":
        unknown = set(d) - set(_KEYS)
        if unknown:
            raise ValueError(f"unknown Cal Library key(s) {sorted(unknown)}")
        return cls(**d)


def _lit(v) -> str:
    """A value as the Cal Library writes it: strings quoted (single quotes
    unless the string holds one), bools and lists as Python's."""
    if isinstance(v, str):
        return repr(v) if "'" not in v else '"' + v + '"'
    return repr(v)


def _tokens(text: str, where: str) -> List[str]:
    """``key=value`` pairs split at spaces outside quotes and brackets
    (``spwmap=[0, 0]``, ``field='a; b'``)."""
    out, cur, quote, depth = [], [], None, 0
    for ch in text:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch in "[(":
            depth += 1
            cur.append(ch)
        elif ch in "])":
            depth -= 1
            cur.append(ch)
        elif ch.isspace() and depth == 0:
            if cur:
                out.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if quote or depth:
        raise ValueError(f"{where}: unclosed {'quote' if quote else 'bracket'}")
    if cur:
        out.append("".join(cur))
    return out


def _parse_line(text: str, where: str) -> ApplyEntry:
    parts = _tokens(text, where)
    d: dict = {}
    for p in parts:
        if "=" not in p:
            raise ValueError(f"{where}: {p!r} is not key=value")
        k, v = p.split("=", 1)
        k = k.strip()
        if k not in _KEYS:
            raise ValueError(f"{where}: unknown key {k!r} (one of {', '.join(_KEYS)})")
        if k in d:
            raise ValueError(f"{where}: {k} given twice")
        try:
            d[k] = ast.literal_eval(v)
        except (ValueError, SyntaxError):
            raise ValueError(f"{where}: {k}={v} is not a Python literal "
                             "(strings need quotes)") from None
    if "caltable" not in d:
        raise ValueError(f"{where}: no caltable=")
    for k in _SELECT:
        if k in d and not isinstance(d[k], str):
            d[k] = ",".join(str(x) for x in d[k]) if isinstance(d[k], (list, tuple)) \
                else str(d[k])
    try:
        return ApplyEntry(**d)
    except ValueError as exc:
        raise ValueError(f"{where}: {exc}") from None


@dataclass(frozen=True)
class ApplySpec:
    """An ordered list of ``ApplyEntry``: what to apply, as a Cal Library.

    Relative table paths are taken from *base* (the callib file's folder,
    or the working directory)."""
    entries: tuple = ()
    base: str = field(default="", compare=False)

    def __post_init__(self):
        object.__setattr__(self, "entries", tuple(
            e if isinstance(e, ApplyEntry) else ApplyEntry.from_dict(e) for e in self.entries))

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self):
        return iter(self.entries)

    def __bool__(self) -> bool:
        return bool(self.entries)

    # ---- Cal Library text ------------------------------------------------------------------

    @classmethod
    def from_text(cls, text: str, base: str = "") -> "ApplySpec":
        """Cal Library *text* (``#`` lines and blank lines skipped)."""
        entries = []
        for n, raw in enumerate(text.splitlines(), 1):
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            entries.append(_parse_line(s, f"line {n}"))
        return cls(tuple(entries), base=base)

    @classmethod
    def from_file(cls, path: str) -> "ApplySpec":
        """A Cal Library file; its relative table paths are taken from its
        folder."""
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            text = f.read()
        return cls.from_text(text, base=os.path.dirname(os.path.abspath(path)))

    def to_text(self, *, absolute: bool = False) -> str:
        """The Cal Library text, a line an entry.  *absolute*: table paths
        made absolute (for a file written somewhere else)."""
        lines = []
        for e in self.entries:
            if absolute:
                e = dataclasses.replace(e, caltable=self.table_path(e))
            lines.append(e.line())
        return "\n".join(lines) + ("\n" if lines else "")

    def with_identity_spwmap(self, nspw: int) -> "ApplySpec":
        """The same, with each entry that has no ``spwmap`` given the
        identity over *nspw* windows (CASA's default, written out)."""
        return ApplySpec(tuple(e if e.spwmap else dataclasses.replace(e, spwmap=list(range(nspw)))
                               for e in self.entries), base=self.base)

    def write(self, path: str) -> str:
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.to_text(absolute=True))
        return path

    # ---- applycal's arguments --------------------------------------------------------------

    @classmethod
    def from_applycal(cls, gaintable: Union[str, Sequence[str]], *, gainfield=None, interp=None,
                      spwmap=None, calwt=None, base: str = "") -> "ApplySpec":
        """The entries ``applycal(gaintable=..., gainfield=..., interp=...,
        spwmap=..., calwt=...)`` would apply.  ``gainfield`` maps (it is
        applycal's field *of the table* to use: a selection, 'nearest', or
        '' for all), so it becomes ``fldmap``; ``interp`` is 'time' or
        'time,freq' per table; ``spwmap`` a list per table (or one list for
        one table)."""
        tables = [gaintable] if isinstance(gaintable, str) else list(gaintable)
        n = len(tables)

        def per(v, what):
            if v is None or v == "" or v == []:
                return [None] * n
            if isinstance(v, (str, bool)) or (what == "spwmap" and v and not isinstance(v[0],
                                                                                       (list, tuple))):
                v = [v]
            v = list(v)
            if len(v) == 1 and n > 1 and what != "spwmap":
                v = v * n
            v = v + [None] * (n - len(v))
            return v[:n]

        fields, interps = per(gainfield, "gainfield"), per(interp, "interp")
        maps, wts = per(spwmap, "spwmap"), per(calwt, "calwt")
        out = []
        for t, gf, it, sm, cw in zip(tables, fields, interps, maps, wts):
            tinterp = finterp = None
            if it:
                bits = [b.strip() for b in str(it).split(",")]
                tinterp = bits[0] or None
                if tinterp and tinterp.endswith("PD"):            # 'linearPD': not in a callib
                    raise ValueError(f"interp={it!r}: the Cal Library has no phase-delay "
                                     "interpolation")
                if tinterp and tinterp.endswith("flag"):          # 'nearestflag': the flags as is
                    tinterp = tinterp[:-4]
                finterp = bits[1] if len(bits) > 1 and bits[1] else None
            out.append(ApplyEntry(caltable=t, tinterp=tinterp, finterp=finterp,
                                  calwt=None if cw is None else bool(cw),
                                  spwmap=list(sm) if sm else None,
                                  fldmap=(gf if gf else None)))
        return cls(tuple(out), base=base)

    # ---- the tables ------------------------------------------------------------------------

    def table_path(self, e: ApplyEntry) -> str:
        p = os.path.expanduser(e.caltable)
        return p if os.path.isabs(p) else os.path.abspath(os.path.join(self.base or os.getcwd(), p))

    def tables(self) -> List[str]:
        """The tables, each once, in order (absolute paths)."""
        seen: list = []
        for e in self.entries:
            p = self.table_path(e)
            if p not in seen:
                seen.append(p)
        return seen

    def stamp(self) -> tuple:
        """What a cached result depends on besides the selection: the text
        and each table's last change (the newest file in it: a flag commit
        rewrites a data file, not the folder)."""
        return (self.to_text(absolute=True),
                tuple((p, _newest(p)) for p in self.tables()))

    def describe(self) -> List[dict]:
        """Each entry checked against its table, without running anything:
        ``{"entry", "line", "path", "exists", "type", "fields", "spws",
        "antennas", "problems"}``.  ``problems`` lists what would stop or
        surprise ``applycal``: a missing table, an unknown type, an
        ``spwmap`` naming a window the table lacks, a BPOLY/GSPLINE table
        (the Cal Library does not take them)."""
        out = []
        for i, e in enumerate(self.entries):
            p = self.table_path(e)
            d = {"entry": i, "line": e.line(), "path": p, "exists": os.path.isdir(p),
                 "type": None, "fields": None, "spws": None, "antennas": None, "problems": []}
            if not d["exists"]:
                d["problems"].append("no such table")
                out.append(d)
                continue
            try:
                from ..toolbox.calplot.reader import CalTableReader
                info = CalTableReader.open(p).info()
                d["type"] = info.caltype
                d["spws"] = [w.id for w in info.spws]
                d["antennas"] = list(info.antennas)
                d["fields"] = sorted({str(f) for f in getattr(info, "fields", ()) or ()})
                if e.spwmap:
                    missing = sorted(set(e.spwmap) - set(d["spws"]))
                    if missing:
                        d["problems"].append(f"spwmap names window(s) {missing} the table "
                                             "has no solutions for")
            except Exception as exc:                                # noqa: BLE001 -- reported
                msg = str(exc)
                if "BPOLY" in msg or "GSPLINE" in msg:
                    msg = "BPOLY and GSPLINE tables cannot be applied through a Cal Library"
                d["problems"].append(msg)
            out.append(d)
        return out


def _newest(path: str) -> float:
    try:
        best = os.path.getmtime(path)
        for root, _dirs, files in os.walk(path):
            for f in files:
                best = max(best, os.path.getmtime(os.path.join(root, f)))
        return best
    except OSError:
        return 0.0
