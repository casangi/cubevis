"""The calibration engine protocol, and choosing an engine (stage A0).

An engine turns (an MS, an ``ApplySpec``, a selection) into calibrated
data that visplot's own readers open: an MS path (or, for another engine,
an MSv4 dataset).  ``resolve_engine(name)``: ``"CASA"`` (the default) is
``CasaCalibrationEngine``, which runs CASA's own code; any other NAME is a
module ``_calengine_NAME`` on the path with a class ``Engine``, as
``_gclean_NAME`` is for interactive clean.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Optional, Protocol, runtime_checkable

__all__ = ["Selection", "CorrectedData", "CalibrationEngine", "resolve_engine"]


@dataclass(frozen=True)
class Selection:
    """Which data to calibrate, in CASA's selection syntax ('' = all).
    Only these rows are written to the scratch data, so a view's
    selection costs seconds where a whole MS costs minutes."""
    field: str = ""
    spw: str = ""
    antenna: str = ""
    scan: str = ""
    timerange: str = ""
    intent: str = ""
    observation: str = ""
    correlation: str = ""
    uvrange: str = ""

    def items(self):
        return [(k, v) for k, v in dataclasses.asdict(self).items() if v]

    def key(self) -> tuple:
        return tuple(self.items())

    def describe(self) -> str:
        return ", ".join(f"{k}={v!r}" for k, v in self.items()) or "all"

    @classmethod
    def of(cls, sel) -> "Selection":
        if sel is None:
            return cls()
        if isinstance(sel, Selection):
            return sel
        return cls(**{k: str(v) for k, v in dict(sel).items() if v not in (None, "")})


@dataclass(frozen=True)
class CorrectedData:
    """What an engine made: calibrated visibilities in ``datacolumn`` of
    the MS at ``path`` (scratch: never the user's), for ``selection``.
    Row and window numbers are the original MS's (not renumbered), so a
    view's selection means the same in both."""
    path: str
    datacolumn: str = "DATA"
    selection: Selection = Selection()
    engine: str = "CASA"
    seconds: float = 0.0
    made: float = 0.0
    stamp: tuple = ()
    from_cache: bool = False


@runtime_checkable
class CalibrationEngine(Protocol):
    """What calibration on the fly needs from an engine."""
    name: str

    def corrected(self, vis: str, spec, selection: Selection, outputvis: str) -> CorrectedData:
        """Write *vis*'s *selection*, calibrated as *spec* says, to the new
        MS *outputvis*; never write *vis*."""
        ...

    def capabilities(self) -> set:
        """Optional extras: ``"jones"`` (can evaluate the antenna terms at
        given times and frequencies)."""
        ...


def resolve_engine(name: Optional[str] = None) -> CalibrationEngine:
    """The engine called *name*: "CASA" (default) or a module
    ``_calengine_NAME`` with a class ``Engine``."""
    name = name or "CASA"
    if name == "CASA":
        from ._casa import CasaCalibrationEngine
        return CasaCalibrationEngine()
    import importlib
    import importlib.util
    mod = f"_calengine_{name}"
    if importlib.util.find_spec(mod) is None:
        raise ImportError(f"no calibration engine {name!r} (a module {mod} on the path)")
    return importlib.import_module(mod).Engine()
