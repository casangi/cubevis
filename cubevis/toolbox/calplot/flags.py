"""flags.py -- what a calplot flag operation is, and how one is made (slice C2a).

The proposal: ``calplot_c2_proposal_2026-12-22.md`` (the project's
notes), section 2.

A flag operation names **solutions, not a box**.  A box drawn on phase
against time takes the solutions under it in x *and* y; what is under a
box depends on the view (re-referenced, unwrapped, in degrees), so the box
is resolved once, when it is drawn, into the solutions it covers.  Each is
a ``Point``::

    (time, antenna, spw, receptor, channel)

with the time in Unix seconds, the antenna and receptor by name, the
window by id and the channel by number -- names and values, not indices,
so a saved operation means the same on the table opened again.  A **reach**
(EDITA's) widens a column to ``ANY``:

========== ===================================== ====================
reach      the operation also takes              column widened
========== ===================================== ====================
receptors  the other receptor(s)                 receptor
spws       every spectral window                 spw
antennas   every antenna, at the same times      antenna
channels   every channel (B, Tsys with channels) channel
========== ===================================== ====================

A point of a view that does not show the table's own solutions widens by
itself: a receptor ratio or difference names both receptors, a K table's
phase evaluated across the band names the solution (its only channel).

Pieces
------
``CalFlagDelta``
    One operation: flag or unflag, its points, its reach, a reason, and
    where it came from (``provenance``).  What ``toolbox/flagging``'s
    ``FlagDB`` needs (``delta_id``, ``seq``, ``with_seq``, ``describe``,
    ``to_dict``, ``from_dict``).
``CalFlagDB``
    ``FlagDB`` for calplot's deltas, with its JSON Lines format.
``points_of``
    The points of some ``CalSamples``, widened by a reach.
``solutions_in_box``, ``solution_at``
    What a box or a click on a plot takes, from ``panel.panel_points``:
    exactly what is drawn there.
``delta_from_box``, ``delta_from_click``
    The two together: an operation, or None when nothing was there.

The reader applies operations (``CalTableReader.apply_flag_deltas``: the
store's flags with the whole list applied, in order) and writes them
(``commit_pending_flags``).  No Bokeh here.
"""
from __future__ import annotations

import dataclasses
import time as _time
import uuid
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

import numpy as np

from ..flagging.db import FlagDB

__all__ = ["ANY", "REACHES", "TIME_TOLERANCE", "CalFlagDelta", "CalFlagDB", "points_of",
           "solutions_in_box", "solution_at", "delta_from_box", "delta_from_click",
           "reach_words", "JSONL_FORMAT", "JSONL_VERSION"]

#: a column a point does not limit
ANY = "*"
#: reach name -> (column of a point it widens, words for it)
REACHES = {
    "receptors": (3, "all receptors"),
    "spws": (2, "all spectral windows"),
    "antennas": (1, "all antennas at those times"),
    "channels": (4, "all channels"),
}
#: a point's time matches a solution's within this (s): the same table's
#: times, written and read back as JSON
TIME_TOLERANCE = 1e-3
#: a click takes the nearest solution drawn within this many pixels
CLICK_PIXELS = 8.0

JSONL_FORMAT = "cubevis.calplot.flagdb"
JSONL_VERSION = 1

Point = tuple  # (time | ANY, antenna | ANY, spw | ANY, receptor | ANY, channel | ANY)


def _point(p) -> Point:
    t, a, w, r, c = p
    return (t if t == ANY else float(t), a if a == ANY else str(a), w if w == ANY else int(w),
            r if r == ANY else str(r), c if c == ANY else int(c))


def reach_words(reach: Iterable[str]) -> list[str]:
    return [REACHES[r][1] for r in REACHES if r in set(reach or ())]


@dataclass(frozen=True)
class CalFlagDelta:
    """One flag operation on solutions (see the module docstring).

    ``points`` are distinct, in the order taken; ``n_solutions`` is how
    many solutions they named when the operation was made (a point with
    ``ANY`` names several).  ``provenance``: the tool (``"box"``,
    ``"click"``, ``"script"``), the quantity and view, the box -- for the
    "Describe pending flags" page; nothing applies it.
    """
    flag: bool
    points: tuple = ()
    reach: tuple = ()
    reason: str = ""
    n_solutions: Optional[int] = None
    provenance: tuple = ()                      # ((key, value), ...)
    delta_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    seq: int = 0
    created: float = field(default_factory=_time.time)

    def __post_init__(self):
        object.__setattr__(self, "points", tuple(_point(p) for p in self.points))
        object.__setattr__(self, "reach", tuple(r for r in REACHES if r in set(self.reach)))
        unknown = set(self.reach) - set(REACHES)
        if unknown:                                                    # pragma: no cover
            raise ValueError(f"unknown reach {sorted(unknown)}")
        if isinstance(self.provenance, dict):
            object.__setattr__(self, "provenance", tuple(self.provenance.items()))

    @property
    def verb(self) -> str:
        return "Flag" if self.flag else "Unflag"

    @property
    def info(self) -> dict:
        return dict(self.provenance)

    def with_seq(self, n: int) -> "CalFlagDelta":
        return dataclasses.replace(self, seq=int(n))

    def antennas(self) -> list[str]:
        return sorted({p[1] for p in self.points if p[1] != ANY})

    def spws(self) -> list[int]:
        return sorted({p[2] for p in self.points if p[2] != ANY})

    def describe(self) -> str:
        """One line: what, how many, of which antennas and windows."""
        n = self.n_solutions if self.n_solutions is not None else len(self.points)
        ants = ("all antennas" if any(p[1] == ANY for p in self.points)
                else ", ".join(self.antennas()[:6]) + (" …" if len(self.antennas()) > 6 else ""))
        spws = ("all windows" if any(p[2] == ANY for p in self.points)
                else "spw " + ",".join(str(w) for w in self.spws()))
        s = f"{self.verb} {n} solution{'s' if n != 1 else ''} ({ants}; {spws})"
        if self.reach:
            s += " \u2014 reaching " + "; ".join(reach_words(self.reach))
        if self.reason:
            s += f" \u2014 {self.reason}"
        return s

    def to_dict(self, json_safe: bool = True) -> dict:
        return {"kind": "calplot.flag", "delta_id": self.delta_id, "seq": self.seq,
                "flag": bool(self.flag), "points": [list(p) for p in self.points],
                "reach": list(self.reach), "reason": self.reason,
                "n_solutions": self.n_solutions,
                "provenance": {k: _plain(v) for k, v in self.provenance},
                "created": self.created, "description": self.describe()}

    @classmethod
    def from_dict(cls, d: dict) -> "CalFlagDelta":
        if d.get("kind", "calplot.flag") != "calplot.flag":
            raise ValueError(f"not a calplot flag operation: kind {d.get('kind')!r}")
        return cls(flag=bool(d["flag"]), points=tuple(tuple(p) for p in d.get("points", ())),
                   reach=tuple(d.get("reach") or ()), reason=str(d.get("reason") or ""),
                   n_solutions=d.get("n_solutions"),
                   provenance=tuple((d.get("provenance") or {}).items()),
                   delta_id=str(d.get("delta_id") or uuid.uuid4().hex),
                   seq=int(d.get("seq") or 0), created=float(d.get("created") or _time.time()))


def _plain(v):
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


class CalFlagDB(FlagDB):
    """The ordered, undoable list of calplot's pending flag operations."""
    delta_type = CalFlagDelta
    JSONL_FORMAT = JSONL_FORMAT
    JSONL_VERSION = JSONL_VERSION


# ---------------------------------------------------------------------- #
# From what is drawn to an operation                                       #
# ---------------------------------------------------------------------- #

def points_of(s, info, reach: Sequence[str] = ()) -> tuple[list[Point], int]:
    """The points of the solutions in *s* (``CalSamples``) with *reach*
    applied, distinct, in order; and how many solutions of *s* they come
    from."""
    widen = {REACHES[r][0] for r in reach or ()}
    if s.evaluated:                       # one entry per frequency of one stored solution
        widen.add(4)
    paired = len(s.receptors) == 1 and len(info.receptors) > 1 and "/" in s.receptors[0]
    if paired:                            # a ratio or difference stands for both receptors
        widen.add(3)
    rec_names = list(info.receptors)
    out, seen = [], set()
    for k in range(len(s)):
        r = int(s.receptor[k])
        p = [float(s.time[k]), info.antennas[int(s.antenna[k])], int(s.spw[k]),
             rec_names[r] if r < len(rec_names) else str(r), int(s.channel[k])]
        for col in widen:
            p[col] = ANY
        p = tuple(p)
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out, len(s)


def solutions_in_box(P, box: dict):
    """The solutions drawn inside *box* (``x0``, ``x1``, ``y0``, ``y1`` in
    the plot's units) of a plot's ``panel_points`` *P*."""
    x0, x1 = sorted((float(box["x0"]), float(box["x1"])))
    y0, y1 = sorted((float(box["y0"]), float(box["y1"])))
    inside = (P.shown & np.isfinite(P.y) & (P.x >= x0) & (P.x <= x1)
              & (P.y >= y0) & (P.y <= y1))
    return P.s.where(inside)


def solution_at(P, click: dict):
    """The solution drawn nearest to a click (``x``, ``y``; ``px``, ``py``:
    the plot's units per screen pixel), if one is within
    ``CLICK_PIXELS``; else an empty selection."""
    px, py = abs(float(click.get("px") or 0)), abs(float(click.get("py") or 0))
    ok = P.shown & np.isfinite(P.y)
    if not ok.any() or px <= 0 or py <= 0:
        return P.s.where(np.zeros(len(P.s), bool))
    d = np.hypot((P.x - float(click["x"])) / px, (P.y - float(click["y"])) / py)
    d = np.where(ok, d, np.inf)
    k = int(np.argmin(d))
    pick = np.zeros(len(P.s), bool)
    if d[k] <= CLICK_PIXELS:
        # the solutions drawn at that spot (several receptors can coincide)
        pick = ok & (np.abs(P.x - P.x[k]) / px < 0.5) & (np.abs(P.y - P.y[k]) / py < 0.5)
    return P.s.where(pick)


def _delta(s, info, flag: bool, reach, reason: str, provenance: dict) -> Optional[CalFlagDelta]:
    if len(s) == 0:
        return None
    pts, n = points_of(s, info, reach)
    return CalFlagDelta(flag=flag, points=tuple(pts), reach=tuple(reach or ()),
                        reason=reason, n_solutions=n, provenance=provenance)


def delta_from_box(P, info, box: dict, *, flag: bool = True, reach: Sequence[str] = (),
                   reason: str = "", provenance: Optional[dict] = None) -> Optional[CalFlagDelta]:
    """The operation a box on a plot (``panel_points`` *P*) makes, or None
    when no solution is drawn inside it."""
    prov = {"tool": "box", "quantity": P.s.quantity, "label": P.s.label,
            "box": [float(box[k]) for k in ("x0", "x1", "y0", "y1")], **(provenance or {})}
    return _delta(solutions_in_box(P, box), info, flag, reach, reason, prov)


def delta_from_click(P, info, click: dict, *, flag: bool = True, reach: Sequence[str] = (),
                     reason: str = "", provenance: Optional[dict] = None) -> Optional[CalFlagDelta]:
    """The operation a click on a plot makes, or None when it was not on a
    solution."""
    prov = {"tool": "click", "quantity": P.s.quantity, "label": P.s.label,
            "at": [float(click["x"]), float(click["y"])], **(provenance or {})}
    return _delta(solution_at(P, click), info, flag, reach, reason, prov)
