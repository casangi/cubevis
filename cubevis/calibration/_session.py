"""Calibration on the fly in this process, with its scratch data cached
(stage A0).

``LocalCalibrationSession.corrected(vis, spec, selection)`` gives the
calibrated data of a selection (``CorrectedData``: a scratch MS path),
made by the engine once and kept while nothing it depends on changes:
the MS, the Cal Library text, each table's last change (a flag commit in
calplot rewrites a table's data file, so it is seen), and the selection.
The scratch MSs live in the session's working folder and go with it
(``close``); at most ``keep`` are kept.  The user's MS is never written.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
from collections import OrderedDict
from typing import Optional

from ._engine import CorrectedData, Selection, resolve_engine
from ._spec import ApplySpec, _newest

__all__ = ["LocalCalibrationSession"]


class LocalCalibrationSession:
    """Calibration on the fly here.  *engine*: a ``CalibrationEngine`` or
    its name (``resolve_engine``); *workdir*: where scratch MSs go (a new
    temporary folder by default, removed by ``close``); *keep*: how many
    results are kept."""

    def __init__(self, engine=None, *, workdir: Optional[str] = None, keep: int = 4) -> None:
        self.engine = engine if engine is not None and not isinstance(engine, str) \
            else resolve_engine(engine)
        self._own_dir = workdir is None
        self.workdir = workdir or tempfile.mkdtemp(prefix="cubevis-calibration-")
        os.makedirs(self.workdir, exist_ok=True)
        self.keep = max(1, int(keep))
        self._made: "OrderedDict[str, CorrectedData]" = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def key(vis: str, spec: ApplySpec, selection: Selection) -> str:
        """What a result depends on, as a short hash."""
        vis = os.path.abspath(os.path.expanduser(vis))
        what = [vis, _newest(vis), list(spec.stamp()), list(selection.key())]
        return hashlib.sha1(json.dumps(what, default=str).encode()).hexdigest()[:16]

    def corrected(self, vis: str, spec, selection=None) -> CorrectedData:
        """The calibrated data of *selection* of *vis* as *spec* says (an
        ``ApplySpec``, Cal Library text, or a callib file's path)."""
        spec = as_spec(spec)
        selection = Selection.of(selection)
        k = self.key(vis, spec, selection)
        with self._lock:
            hit = self._made.get(k)
            if hit is not None and os.path.isdir(hit.path):
                self._made.move_to_end(k)
                from dataclasses import replace
                return replace(hit, from_cache=True)
            out = os.path.join(self.workdir, f"corrected-{k}.ms")
            made = self.engine.corrected(vis, spec, selection, out)
            self._made[k] = made
            while len(self._made) > self.keep:
                _, old = self._made.popitem(last=False)
                _remove(old.path)
            return made

    def results(self) -> list:
        """What is cached, oldest first."""
        return list(self._made.values())

    def clear(self) -> None:
        with self._lock:
            for r in self._made.values():
                _remove(r.path)
            self._made.clear()

    def close(self) -> None:
        self.clear()
        if self._own_dir:
            shutil.rmtree(self.workdir, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def as_spec(spec) -> ApplySpec:
    """An ``ApplySpec`` from one, from Cal Library text, or from a callib
    file's path."""
    if isinstance(spec, ApplySpec):
        return spec
    if isinstance(spec, str):
        if "\n" not in spec and "caltable=" not in spec and os.path.isfile(os.path.expanduser(spec)):
            return ApplySpec.from_file(spec)
        return ApplySpec.from_text(spec)
    raise TypeError(f"not a calibration to apply: {type(spec).__name__}")


def _remove(path: str) -> None:
    shutil.rmtree(path, ignore_errors=True)
    try:
        os.unlink(path + ".callib.txt")
    except OSError:
        pass
