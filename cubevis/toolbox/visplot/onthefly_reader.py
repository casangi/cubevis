"""onthefly_reader.py
=====================
visplot's "corrected (on the fly)" data column (stage A1a, 2026-12-28).

``OnTheFlyReader`` wraps a ``LocalVisibilityReader`` on an MSv2.  A call
whose selection asks for :data:`ON_THE_FLY` is answered from scratch data:
the selection calibrated by ``cubevis.calibration`` (CASA's own code, into
an MS in a scratch folder), opened by visplot's arcae reader like any MS.
Every other call goes to the reader it wraps, unchanged.  The user's MS is
never written; flags are always the user's MS's (pending and written).

Which scratch data
------------------
A scratch MS holds the rows of the view's fields, windows and scans, and
is used again for every view it covers (another time range, antenna or
correlation inside it).  It is narrowed further only when needed to stay
under the size limit (preference ``calibration.scratch_gb``, 2 GB): first
to the view's time range, then to its antennas or baselines, then to its
correlations.  Each step means more remaking when the view moves.  If even
the narrowest is over the limit, the view is refused with the estimate
(``SelectionTooLargeError``: shown as a message, not a fault) -- a long
copy is never started by surprise.  Channels are never narrowed: a channel
selection renumbers the scratch MS's channels.

The estimate is the visibilities alone (complex64, 8 bytes a sample, over
the selected rows' time x baseline grid); the scratch MS also holds flags
and weights, so the folder can be somewhat larger.

A scratch MS is made again when the MS or a table changes (a flag commit
here, or Write flags in calplot): looked at, at most once each
:data:`STAMP_SECONDS`.

In the remote worker (``remote_registrations``) the same class wraps the
worker's reader: the scratch data are made on the data's host.
"""
from __future__ import annotations

import dataclasses
import functools
import logging
import os
import shutil
import threading
import time
from typing import Any, Optional

log = logging.getLogger(__name__)

#: the data column's name (the Data drawer's option, ``SelectionSpec.data_column``)
ON_THE_FLY = "CORRECTED (ON THE FLY)"
#: what ``datacolumn=`` also accepts for it (upper case)
ON_THE_FLY_ALIASES = ("CORRECTED (ON THE FLY)", "ON THE FLY", "ONTHEFLY", "ON-THE-FLY",
                      "OTF", "CORRECTED_ONTHEFLY", "CORRECTED ON THE FLY")
#: the size limit when no preference sets one (GB, 10**9 bytes)
DEFAULT_SCRATCH_GB = 2.0
#: bytes per visibility sample in the estimate (complex64)
SAMPLE_BYTES = 8
#: how often (s) at most the MS and the tables are looked at for changes
STAMP_SECONDS = 2.0
#: time padding (s) of a scratch MS's time range: a superset; the scratch
#: reader then applies the view's exact range
TIME_PAD = 0.5

_CAL_ARGS = ("callib", "gaintable", "gainfield", "interp", "spwmap", "calwt")


def is_on_the_fly(data_column) -> bool:
    return str(data_column or "").strip().upper() in ON_THE_FLY_ALIASES


def normalize_datacolumn(value) -> str:
    """``datacolumn=`` as visplot keeps it: upper case, any on-the-fly
    alias as :data:`ON_THE_FLY`."""
    v = str(value or "data").strip().upper()
    return ON_THE_FLY if v in ON_THE_FLY_ALIASES else v


def title_column(data_column) -> str:
    """The data column as a plot title names it: nothing for DATA,
    ``"CORRECTED (OTF)"`` for :data:`ON_THE_FLY`, else the column."""
    col = normalize_datacolumn(data_column)
    if col in ("DATA", ""):
        return ""
    return "CORRECTED (OTF)" if col == ON_THE_FLY else col


def _given(v) -> bool:
    return v is not None and v != "" and v != [] and v != ()


def calibration_arguments(callib=None, gaintable=None, gainfield=None, interp=None,
                          spwmap=None, calwt=None) -> Optional[dict]:
    """The calibration arguments given (plain data, for the remote wire),
    or None when none is.  ``callib`` and ``gaintable`` are exclusive."""
    args = dict(callib=callib, gaintable=gaintable, gainfield=gainfield, interp=interp,
                spwmap=spwmap, calwt=calwt)
    if _given(callib) and _given(gaintable):
        raise ValueError("give callib= (a Cal Library) or gaintable= (with gainfield=, "
                         "interp=, spwmap=, calwt=), not both")
    if not _given(callib) and not _given(gaintable):
        extra = [k for k in ("gainfield", "interp", "spwmap", "calwt") if _given(args[k])]
        if extra:
            raise ValueError(f"{', '.join(extra)}= given without gaintable=")
        return None
    out = {k: v for k, v in args.items() if _given(v)}
    for k, v in list(out.items()):
        if isinstance(v, tuple):
            out[k] = list(v)
    return out


def spec_from_arguments(args: Optional[dict]):
    """The ``ApplySpec`` the arguments describe (``calibration_arguments``),
    or None.  A ``callib`` is Cal Library text or a file's path."""
    if not args:
        return None
    from cubevis.calibration import ApplySpec, as_spec
    if _given(args.get("callib")):
        spec = as_spec(args["callib"])
    else:
        spec = ApplySpec.from_applycal(args["gaintable"], gainfield=args.get("gainfield"),
                                       interp=args.get("interp"), spwmap=args.get("spwmap"),
                                       calwt=args.get("calwt"))
    if not spec:
        raise ValueError("the calibration to apply has no tables")
    return spec


# ---------------------------------------------------------------------- #
# What a scratch MS covers                                                 #
# ---------------------------------------------------------------------- #

@dataclasses.dataclass(frozen=True)
class Coverage:
    """The rows of a view, or of a scratch MS (None: all)."""
    fields: Optional[frozenset] = None          # names
    spws: Optional[frozenset] = None            # CASA ids
    scans: Optional[frozenset] = None           # names
    time: Optional[tuple] = None                # (t0, t1) UNIX s
    antennas: Optional[frozenset] = None        # names: every baseline with one
    baselines: Optional[frozenset] = None       # frozenset({a, b}) pairs
    corrs: Optional[frozenset] = None

    def covers(self, want: "Coverage") -> bool:
        for f in ("fields", "spws", "scans", "corrs"):
            mine, theirs = getattr(self, f), getattr(want, f)
            if mine is not None and (theirs is None or not theirs <= mine):
                return False
        if self.time is not None:
            if want.time is None or want.time[0] < self.time[0] or want.time[1] > self.time[1]:
                return False
        if self.antennas is not None:
            if want.baselines is not None:
                if not all(p & self.antennas for p in want.baselines):
                    return False
            elif want.antennas is None or not want.antennas <= self.antennas:
                return False
        if self.baselines is not None:
            if want.baselines is None or not want.baselines <= self.baselines:
                return False
        return True


@dataclasses.dataclass
class _Scratch:
    coverage: Coverage
    made: Any                     # CorrectedData
    reader: Any                   # LocalVisibilityReader
    column: str                   # its selections' data_column
    nbytes: int
    solution_flagged: int = 0     # samples flagged by their solutions (A1c)


class OnTheFlyReader:
    """*base*: the ``LocalVisibilityReader`` of the MSv2 at *vis*; *spec*:
    the ``ApplySpec`` to apply; *limit_gb*: the scratch size limit;
    *workdir*: the scratch folder (None: a new temporary one); *engine*:
    a calibration engine or its name (``cubevis.calibration``); *session*:
    a ``LocalCalibrationSession`` to use instead (tests)."""

    def __init__(self, base, vis: str, spec, *, limit_gb: Optional[float] = None,
                 workdir: Optional[str] = None, engine=None, session=None,
                 keep: int = 4) -> None:
        from cubevis.calibration import as_spec
        self._base = base
        self._vis = os.path.abspath(os.path.expanduser(vis))
        # None: nothing to apply yet (A1b: the Calibration drawer sets it)
        self.spec = as_spec(spec) if spec else None
        self.limit_bytes = int(float(limit_gb if limit_gb is not None else DEFAULT_SCRATCH_GB)
                               * 1e9)
        self.workdir = os.path.abspath(os.path.expanduser(workdir)) if workdir else None
        self._engine, self._keep = engine, keep
        # made when first needed (_make): a visplot that never calibrates
        # makes no scratch folder
        self._session = session
        self._own_session = session is None
        self._scratch: list = []
        self._lock = threading.RLock()
        self._pending = None               # the last set_pending_flags arguments
        self._frame_mb = None
        self._stamp = None
        self._stamp_at = 0.0
        #: what the last scratch MS was (for the status line)
        self.last_note = ""

    # ---- wrapping -------------------------------------------------------------------------

    @property
    def base(self):
        return self._base

    def __getattr__(self, name):
        # anything not routed here is the wrapped reader's
        base = self.__dict__.get("_base")
        if name.startswith("__") or base is None:
            raise AttributeError(name)
        return getattr(base, name)

    def __repr__(self) -> str:  # pragma: no cover
        return f"OnTheFlyReader({self._base!r}, {len(self.spec) if self.spec else 0} table(s))"

    @property
    def _backend(self):
        return self._base._backend

    # ---- the data methods -----------------------------------------------------------------

    def _route(self, selection):
        if selection is None or not is_on_the_fly(getattr(selection, "data_column", None)):
            return self._base, selection
        if not self.spec:
            raise CalibrationNotSet(
                "No calibration to apply: add tables in the Calibration drawer "
                "(or give callib= or gaintable=)")
        sc = self._scratch_for(selection)
        return sc.reader, self._for_scratch(selection, sc)

    def query_raster(self, y_dim, x_dim, quantity, selection, polarization=None,
                     max_cells: int = 2_000_000):
        r, s = self._route(selection)
        return r.query_raster(y_dim=y_dim, x_dim=x_dim, quantity=quantity, selection=s,
                              polarization=polarization, max_cells=max_cells)

    def query_columns(self, xaxis, layers, selection, **kw):
        r, s = self._route(selection)
        return r.query_columns(xaxis, layers, s, **kw)

    def probe_scatter_region(self, x_axis, yaxes, selection, x_range, y_range,
                             max_samples: int = 200_000):
        r, s = self._route(selection)
        return r.probe_scatter_region(x_axis, yaxes, s, x_range, y_range,
                                      max_samples=max_samples)

    def identity_tables(self, selection, *, polarization=None):
        r, s = self._route(selection)
        return r.identity_tables(s, polarization=polarization)

    def axis_info(self, axis, selection=None, query: str = "columns"):
        r, s = self._route(selection)
        return r.axis_info(axis, s, query)

    def baselines_with_rows(self, selection=None):
        r, s = self._route(selection)
        return r.baselines_with_rows(s)

    def scans_with_rows(self, selection=None):
        r, s = self._route(selection)
        return r.scans_with_rows(s)

    def axis_runs(self, selection=None, dim="time"):
        r, s = self._route(selection)
        return r.axis_runs(s, dim)

    def preload(self, selection, budget_mb=None) -> dict:
        r, s = self._route(selection)
        for other in self._readers():
            if other is not r:
                other.drop_preload()
        return r.preload(s, budget_mb)

    def drop_preload(self, key=None) -> None:
        for r in self._readers():
            r.drop_preload(key)

    def set_frame_cache_limit_mb(self, mb: float) -> None:
        self._frame_mb = mb
        for r in self._readers():
            r.set_frame_cache_limit_mb(mb)

    def metadata(self) -> dict:
        meta = dict(self._base.metadata())
        cols = list(meta.get("data_columns") or ["DATA"])
        if ON_THE_FLY not in cols:
            cols.append(ON_THE_FLY)
        meta["data_columns"] = cols
        return meta

    # ---- flags: the user's MS's, shown on the scratch data too ---------------------------

    def set_pending_flags(self, deltas, version: int = 0, apply: bool = True,
                          proposal=None) -> None:
        self._base.set_pending_flags(deltas, version, apply, proposal)
        with self._lock:
            self._pending = (list(deltas or ()), version, apply, proposal)
            scratch = list(self._scratch)
        for sc in scratch:
            sc.reader.set_pending_flags(deltas, version, apply, proposal)

    def evaluate_flag_request(self, request: dict) -> dict:
        r, s = self._route(request.get("selection"))
        if r is self._base:
            return self._base.evaluate_flag_request(request)
        # The box is resolved on the calibrated data (what is drawn); the
        # operation names times, baselines, frequencies and correlations,
        # so it means the same in the user's MS.
        req = dict(request, selection=s, data_column=ON_THE_FLY)
        return r.evaluate_flag_request(req)

    def probe_flag_region(self, request: dict) -> dict:
        r, s = self._route(request.get("selection"))
        if r is self._base:
            return self._base.probe_flag_region(request)
        return r.probe_flag_region(dict(request, selection=s))

    def commit_pending_flags(self, deltas, **options) -> dict:
        out = self._base.commit_pending_flags(deltas, **options)
        self.forget()
        return out

    def restore_flag_backup(self, backup_path: str) -> dict:
        out = self._base.restore_flag_backup(backup_path)
        self.forget()
        return out

    # ---- the scratch data -----------------------------------------------------------------

    def _readers(self) -> list:
        with self._lock:
            return [self._base] + [sc.reader for sc in self._scratch]

    def forget(self) -> None:
        """Drop every scratch MS (the MS or a table changed)."""
        with self._lock:
            old, self._scratch = self._scratch, []
            self._stamp = None
        for sc in old:
            _close(sc.reader)
        try:
            if self._session is not None:
                self._session.clear()
        except Exception:                                   # noqa: BLE001
            log.debug("calibration session clear failed", exc_info=True)

    def close(self) -> None:
        self.forget()
        if self._own_session and self._session is not None:
            self._close_session()
        close = getattr(self._base, "close", None)          # the user's MS
        if close is not None:
            close()

    # ---- what the Calibration drawer changes (A1b) ----------------------------------------

    def set_spec(self, spec) -> bool:
        """What to apply (an ``ApplySpec``, Cal Library text, or None for
        nothing).  Returns whether it changed; when it did, every scratch
        MS is dropped."""
        from cubevis.calibration import as_spec
        new = as_spec(spec) if spec else None
        old_text = self.spec.to_text() if self.spec else ""
        new_text = new.to_text() if new else ""
        if new_text == old_text and (new is None or self.spec is None
                                     or new.stamp() == self.spec.stamp()):
            self.spec = new if new is not None else self.spec
            return False
        self.spec = new
        self.forget()
        return True

    def set_scratch(self, *, limit_gb: Optional[float] = None,
                    workdir: Optional[str] = "\0") -> None:
        """The size limit (GB) and the scratch folder (None: a new temporary
        one).  A new folder takes effect for the next scratch MS; the ones
        made stay where they are until dropped."""
        if limit_gb is not None:
            if not float(limit_gb) > 0:
                raise ValueError("the scratch size limit must be more than 0 GB")
            self.limit_bytes = int(float(limit_gb) * 1e9)
        if workdir != "\0":
            new = os.path.abspath(os.path.expanduser(workdir)) if workdir else None
            if new != self.workdir:
                self.workdir = new
                if self._own_session and self._session is not None:
                    self.forget()
                    self._close_session()

    def status(self) -> dict:
        """For the Calibration drawer: the last scratch MS made, the limit,
        the folder, how many scratch MSs are kept and their size, and how
        many samples of the newest are flagged by their solutions."""
        with self._lock:
            n = len(self._scratch)
            nbytes = sum(sc.nbytes for sc in self._scratch)
            solflag = getattr(self._scratch[-1], "solution_flagged", 0) if n else 0
        folder = self.workdir
        if self._session is not None:
            folder = getattr(self._session, "workdir", None) or folder
        return {"note": self.last_note, "limit_gb": self.limit_bytes / 1e9,
                "workdir": self.workdir, "folder": folder, "scratch": n, "bytes": nbytes,
                "tables": len(self.spec) if self.spec else 0,
                "solution_flagged": int(solflag)}

    def _close_session(self) -> None:
        made = getattr(self, "_made_dir", None)
        self._session.close()
        self._session = None
        if made:                                # the folder made inside scratch_dir
            shutil.rmtree(made, ignore_errors=True)
            self._made_dir = None

    def _session_now(self):
        if self._session is None:
            from cubevis.calibration import LocalCalibrationSession
            workdir = None
            if self.workdir:
                import tempfile
                os.makedirs(self.workdir, exist_ok=True)
                workdir = tempfile.mkdtemp(prefix="cubevis-calibration-", dir=self.workdir)
                self._made_dir = workdir
            self._session = LocalCalibrationSession(self._engine, workdir=workdir,
                                                     keep=self._keep)
        return self._session

    def _check_stamp(self) -> None:
        now = time.monotonic()
        if self._stamp is not None and now - self._stamp_at < STAMP_SECONDS:
            return
        from cubevis.calibration._spec import _newest
        stamp = (self.spec.stamp() if self.spec else (), _newest(self._vis))
        self._stamp_at = now
        if self._stamp is not None and stamp != self._stamp:
            log.info("visplot: the MS or a calibration table changed; the calibrated "
                     "data will be made again")
            self.forget()
        self._stamp = stamp

    def _scratch_for(self, selection) -> _Scratch:
        with self._lock:
            self._check_stamp()
            want = self.coverage_of(selection)
            for sc in list(self._scratch):
                if not os.path.isdir(sc.made.path):          # the session let it go
                    self._scratch.remove(sc)
                    _close(sc.reader)
                    continue
                if sc.coverage.covers(want):
                    return sc
            cov, nbytes = self._choose(want)
            return self._make(cov, nbytes)

    # what each narrowing step adds, coarsest first
    _STEPS = (("fields", "spws", "scans"), ("time",), ("antennas", "baselines"), ("corrs",))

    def _choose(self, want: Coverage):
        """The coarsest coverage of *want* under the limit, and its size."""
        tried, keep = [], {}
        last = None
        for step in self._STEPS:
            keep.update({f: getattr(want, f) for f in step})
            cov = Coverage(**keep)
            if tried and cov == tried[-1][0]:
                continue
            nbytes = self.estimate(cov)
            tried.append((cov, nbytes))
            last = (cov, nbytes)
            if nbytes <= self.limit_bytes:
                if len(tried) > 1:
                    log.info("visplot on the fly: the view's %s would be %s; narrowed to %s",
                             "windows and scans", _gb(tried[0][1]), _gb(nbytes))
                return cov, nbytes
        from .data.reader import SelectionTooLargeError
        raise SelectionTooLargeError(
            f"Calibrating this view on the fly would copy about {_gb(last[1])} of "
            f"visibilities to scratch data (fields, windows and scans alone: "
            f"{_gb(tried[0][1])}), over the {_gb(self.limit_bytes)} limit "
            f"(preference calibration.scratch_gb). Select fewer windows, scans, "
            f"antennas or a shorter time range, or raise the limit.")

    def estimate(self, cov: Coverage) -> int:
        """Bytes of visibilities (``SAMPLE_BYTES`` a sample) in *cov*."""
        from .selection import SelectionSpec
        b = self._backend
        spec = SelectionSpec(
            field_names=sorted(cov.fields) if cov.fields is not None else None,
            spw=self._idents_of(cov.spws), scan=sorted(cov.scans) if cov.scans else None,
            time_range=cov.time,
            baselines=_both_orders(cov.baselines) if cov.baselines is not None else None,
            antenna_names=sorted(cov.antennas) if cov.antennas is not None else None,
            correlation=sorted(cov.corrs) if cov.corrs is not None else None,
            autocorr="include")
        n = 0
        for raw in b._iter_visibility_partitions(spec):
            ds = b._apply_selection(raw, spec)
            s = 1
            for d in ("time", "baseline_id", "frequency", "polarization"):
                s *= int(ds.sizes.get(d, 1))
            n += s
        return n * SAMPLE_BYTES

    def _make(self, cov: Coverage, nbytes: int) -> _Scratch:
        from .local_visibility_reader import LocalVisibilityReader
        from .calibration_flags import solution_flags
        sel = self.casa_selection(cov)
        t0 = time.perf_counter()
        made = self._session_now().corrected(self._vis, self.spec, sel)
        corrected = str(made.datacolumn).upper().startswith("CORRECTED")
        sol = solution_flags(self._vis, made.path)
        backend = ScratchBackend(made.path, solution=sol,
                                 data_column="CORRECTED_DATA" if corrected else "DATA")
        # xarray-ms's warnings about the MS's metadata (an empty PROCESSOR
        # table, the UVW frame, ...) were given for the user's MS already;
        # the scratch MS is a copy of it, so they would only repeat.
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            backend.open()
        reader = LocalVisibilityReader(backend)
        if self._frame_mb is not None:
            reader.set_frame_cache_limit_mb(self._frame_mb)
        if self._pending is not None:
            reader.set_pending_flags(*self._pending)
        sc = _Scratch(cov, made, reader, "CORRECTED" if corrected else "DATA", nbytes)
        sc.solution_flagged = sol.nsamples
        self._scratch.append(sc)
        self.last_note = (f"calibrated {_gb(nbytes)} ({sel.describe()}) in "
                          f"{time.perf_counter() - t0:.1f} s"
                          + (" (made before)" if made.from_cache else "")
                          + (f"; {sol.nsamples:,} sample(s) flagged by their solutions"
                             if sol.nsamples else ""))
        log.info("visplot on the fly: %s", self.last_note)
        return sc

    # ---- selections -----------------------------------------------------------------------

    def coverage_of(self, sel) -> Coverage:
        """The rows *sel* (a ``SelectionSpec``) asks for."""
        pairs = ants = None
        if getattr(sel, "baselines", None) is not None:
            pairs = frozenset(frozenset((str(a), str(b))) for a, b in sel.baselines)
        elif getattr(sel, "antenna_names", None) is not None:
            ants = frozenset(str(a) for a in sel.antenna_names)
        tr = getattr(sel, "time_range", None)
        return Coverage(
            fields=_set(getattr(sel, "field_names", None)),
            spws=self._casa_spws(getattr(sel, "spw", None)),
            scans=_set(getattr(sel, "scan", None)),
            time=(float(tr[0]), float(tr[1])) if tr is not None else None,
            antennas=ants, baselines=pairs,
            corrs=_set(getattr(sel, "correlation", None)))

    def _spw_keys(self) -> dict:
        """``{str(ident): (SpwKey, CASA id or None)}`` of the user's MS."""
        cached = self.__dict__.get("_cv_spw_keys")
        if cached is None:
            from .flag_engine import spw_table
            ids = {str(k.ident): v for k, v in self._backend.spw_casa_ids().items()}
            cached = {str(k.ident): (k, ids.get(str(k.ident)))
                      for k, _f in spw_table(self._backend)}
            self.__dict__["_cv_spw_keys"] = cached
        return cached

    def _casa_spws(self, idents) -> Optional[frozenset]:
        if idents is None:
            return None
        keys = self._spw_keys()
        out = []
        for i in idents:
            hit = keys.get(str(i))
            if hit is None or hit[1] is None:
                return None              # not known as a CASA id: every window
            out.append(int(hit[1]))
        return frozenset(out)

    def _idents_of(self, spws) -> Optional[list]:
        if spws is None:
            return None
        return [k.ident for k, cid in self._spw_keys().values() if cid in spws]

    def casa_selection(self, cov: Coverage):
        """The CASA selection (``cubevis.calibration.Selection``) of *cov*:
        fields, antennas by number (a name can be a number), windows,
        scans, a padded time range, correlations."""
        from cubevis.calibration import Selection
        from .flag_casa import casa_time
        b = self._backend
        field = ""
        if cov.fields is not None:
            fmap = b._field_id_map()
            ids = [fmap.get(f) for f in cov.fields]
            if all(i is not None for i in ids):
                field = ",".join(str(i) for i in sorted(ids))
        antenna = ""
        if cov.antennas is not None or cov.baselines is not None:
            amap = self._antenna_ids()
            if cov.antennas is not None:
                ids = [amap.get(a) for a in cov.antennas]
                if ids and all(i is not None for i in ids):
                    antenna = ";".join(f"{i}&&*" for i in sorted(ids))
            elif all(a in amap for p in cov.baselines for a in p):
                bits = []
                for a, c in _both_orders(cov.baselines):
                    i, j = amap[a], amap[c]
                    if i <= j:
                        bits.append(f"{i}&&{j}" if i == j else f"{i}&{j}")
                antenna = ";".join(sorted(set(bits)))
        timerange = ""
        if cov.time is not None:
            timerange = (f"{casa_time(cov.time[0] - TIME_PAD)}~"
                         f"{casa_time(cov.time[1] + TIME_PAD)}")
        return Selection(
            field=field,
            spw=",".join(str(i) for i in sorted(cov.spws)) if cov.spws is not None else "",
            scan=",".join(sorted(cov.scans, key=_num)) if cov.scans is not None else "",
            antenna=antenna, timerange=timerange,
            correlation=",".join(sorted(cov.corrs)) if cov.corrs is not None else "")

    def _antenna_ids(self) -> dict:
        cached = self.__dict__.get("_cv_antenna_ids")
        if cached is None:
            from arcae import table as _arcae_table
            t = _arcae_table(os.path.join(self._vis, "ANTENNA"))
            try:
                names = t.getcol("NAME")
            finally:
                t.close()
            cached = {}
            for i, n in enumerate(names):
                cached.setdefault(str(n), i)
            self.__dict__["_cv_antenna_ids"] = cached
        return cached

    def _for_scratch(self, sel, sc: _Scratch):
        """*sel* for the scratch reader: its data column, and the window
        identities of the scratch MS (they are matched by frequencies: a
        same-named window's disambiguated name can differ there)."""
        out = dataclasses.replace(sel, data_column=sc.column)
        if sel.spw is not None:
            from .flag_engine import spw_table
            keys = self._spw_keys()
            theirs = [k for k, _f in spw_table(sc.reader._backend)]
            spw = []
            for i in sel.spw:
                hit = keys.get(str(i))
                match = [k.ident for k in theirs if hit is not None and k.matches(hit[0])]
                spw.extend(match if match else [i])
            out.spw = spw
        return out


def _both_orders(pairs) -> list:
    """``[(a, b), (b, a), ...]`` of frozenset pairs (one name: an
    autocorrelation, ``(a, a)``)."""
    out = set()
    for p in pairs:
        ab = sorted(p)
        a, b = (ab[0], ab[-1])
        out.update({(a, b), (b, a)})
    return sorted(out)


def _set(v) -> Optional[frozenset]:
    return None if v is None else frozenset(str(x) for x in v)


def _num(s: str):
    return (0, int(s)) if str(s).isdigit() else (1, str(s))


def _gb(n: float) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e8 else f"{n / 1e6:.0f} MB"


def _close(reader) -> None:
    try:
        reader._backend.close()
    except Exception:                                       # noqa: BLE001
        log.debug("closing a scratch reader failed", exc_info=True)


class CalibrationNotSet(ValueError):
    """The on-the-fly column asked for with nothing to apply."""


def can_calibrate(reader) -> bool:
    """Whether *reader* reads an MSv2 (what calibration on the fly takes)."""
    from .data.msv2_backend import MSv2Backend
    return isinstance(getattr(reader, "_backend", None), MSv2Backend)


def wrap_reader(reader, vis: str, args: Optional[dict], *, prefs=None, engine=None):
    """*reader* wrapped for on-the-fly calibration: always, for an MSv2
    (A1b: the Calibration drawer can set what to apply later), with what
    *args* (``calibration_arguments``) give, if anything; else *reader*
    itself, and *args* refused.  The size limit and scratch folder are the
    ``calibration`` preferences."""
    spec = spec_from_arguments(args)
    if not can_calibrate(reader):
        if spec is not None:
            raise ValueError("calibration on the fly needs an MSv2 (a measurement set) "
                             "for now")
        return reader
    limit = workdir = None
    if prefs is not None:
        limit = prefs.get("calibration", "scratch_gb")
        workdir = prefs.get("calibration", "scratch_dir")
    return OnTheFlyReader(reader, vis, spec, limit_gb=limit, workdir=workdir, engine=engine)


@functools.lru_cache(maxsize=None)
def _scratch_backend_class():
    from .data.msv2_backend import MSv2Backend

    class _ScratchBackend(MSv2Backend):
        """The scratch MS of calibration on the fly (A1c).  Its FLAG is the
        user's flags *or* the solutions' (applycal's calflag); this backend
        gives them apart: ``_disk_flag_mask`` is the user's, and
        ``_solution_flag_mask`` the samples flagged by their solutions only
        (``calibration_flags``)."""

        def __init__(self, path, solution=None, **kw):
            super().__init__(path, **kw)
            self._cv_solution = solution

        def _solution_flag_mask(self, ds):
            sol = self._cv_solution
            if not sol:
                return None
            from .flag_engine import _bdim
            return sol.mask_for(ds, _bdim(self))

        def _disk_flag_mask(self, ds):
            flag = super()._disk_flag_mask(ds)
            sol = self._solution_flag_mask(ds)
            return flag if sol is None else (flag & ~sol)

    return _ScratchBackend


def ScratchBackend(path, solution=None, **kw):
    """A backend on a scratch MS that keeps its solution flags apart."""
    return _scratch_backend_class()(path, solution=solution, **kw)
