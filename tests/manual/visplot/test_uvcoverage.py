"""
test_uvcoverage.py
==================
uvcoverage slice 1 (2026-12): U and V in wavelengths, flagged uv points
hidden on every path, U / V as a scatter Y on MSv4, scatter boxes on U / V,
per-window averaging of the uv positions, the ``uvcoverage`` preset, and
kλ / Mλ axis labels.

Location in repository:
    cubevis/tests/manual/visplot/test_uvcoverage.py

Run:
    pytest cubevis/tests/manual/visplot/test_uvcoverage.py -v

Sections
--------
1. Vocabulary       Axis.U_LAMBDA / V_LAMBDA, UV_PLANE_AXES, dropdown options
2. Values           per-channel u, v in wavelengths against the MS's own UVW
                    and channel frequencies, both backends, both frame paths
                    (cached raw frames, and the legacy per-flag-state path)
3. Flags            flagged samples are not drawn on either path; the
                    "flagged" view (Show flagged data) draws exactly them
4. Averaging        Average over channels = All: one point per baseline,
                    integration and window, at the mean frequency of the
                    window's unflagged channels; a fully flagged window has
                    no point
5. Flag boxes       a box in the uv plane addresses the samples behind it,
                    through the cached frames and through the MS path (which
                    raised for U / V as Y before this slice)
6. Preset           constructor, button JS, View group, help
7. Labels           kλ / Mλ prefixes; "mean" in the averaged title

The simulated data: 4 antennas (6 baselines), 6 integrations, two spectral
windows of 4 channels (1.0-1.3 GHz and 8.0-8.3 GHz), XX and YY, with UVW
written per row (u = 1000 (a1+1)(a2+1) + 10 k, v = 500 (a2-a1) - 7 k for
integration k).  Integration 0 of baseline 0-1: window 0 flagged in every
channel, window 1 in channels 0 and 1 (both correlations).

What is NOT covered: anything only a browser shows (the button setting the
gear tab and the coloring; checked live with devel/tools/visplot_headless).
"""
from __future__ import annotations

import warnings

import numpy as np
import pytest
import xarray as xr

from cubevis.toolbox.visplot.axes import Axis, UV_PLANE_AXES
from cubevis.toolbox.visplot.selection import SelectionSpec

C = 299_792_458.0
NTIME, NANT, NCHAN = 6, 4, 4
FREQS = (np.array([1.0, 1.1, 1.2, 1.3]) * 1e9, np.array([8.0, 8.1, 8.2, 8.3]) * 1e9)


def _uvw(a1, a2, k):
    return (1000.0 * (a1 + 1) * (a2 + 1) + 10.0 * k, 500.0 * (a2 - a1) - 7.0 * k, 0.0)


def _flagged(k, a1, a2, spw):
    """Channels flagged (both correlations) for one row."""
    if k == 0 and (a1, a2) == (0, 1):
        return [0, 1, 2, 3] if spw == 0 else [0, 1]
    return []


@pytest.fixture(scope="module")
def uv_ms(tmp_path_factory):
    sim = pytest.importorskip("xarray_ms.testing.simulator")
    from arcae.lib.arrow_tables import Table
    path = str(tmp_path_factory.mktemp("uvcov") / "uv.ms")
    sim.MSStructureSimulator(
        ntime=NTIME, nantenna=NANT, auto_corrs=False,
        data_description=[(NCHAN, ["XX", "YY"]), (NCHAN, ["XX", "YY"])],
        simulate_data=True).simulate_ms(path)
    spw = Table.from_filename(path + "::SPECTRAL_WINDOW", readonly=False)
    try:
        spw.putcol("CHAN_FREQ", np.stack(FREQS))
        spw.putcol("REF_FREQUENCY", np.array([FREQS[0][0], FREQS[1][0]]))
    finally:
        spw.close()
    tab = Table.from_filename(path, readonly=False)
    try:
        t = np.asarray(tab.getcol("TIME"))
        ut = np.unique(t)
        k = np.searchsorted(ut, t)
        a1 = np.asarray(tab.getcol("ANTENNA1"))
        a2 = np.asarray(tab.getcol("ANTENNA2"))
        dd = np.asarray(tab.getcol("DATA_DESC_ID"))
        uvw = np.array([_uvw(a1[i], a2[i], k[i]) for i in range(len(t))])
        tab.putcol("UVW", uvw)
        flag = np.zeros(np.asarray(tab.getcol("FLAG")).shape, bool)
        for i in range(len(t)):
            for c in _flagged(k[i], a1[i], a2[i], dd[i]):
                flag[i, c, :] = True
        tab.putcol("FLAG", flag)
        tab.putcol("FLAG_ROW", np.zeros(len(t), bool))
        # Two scans (slice 3, time windows): integrations 0-3 and 4-5.
        tab.putcol("SCAN_NUMBER", np.where(k < 4, 1, 2).astype(np.int32))
    finally:
        tab.close()
    return path


@pytest.fixture(scope="module")
def uv_ps(uv_ms, tmp_path_factory):
    out = str(tmp_path_factory.mktemp("uvcovps") / "uv.ps.zarr")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        xr.open_datatree(uv_ms, engine="xarray-ms:msv2",
                         partition_schema=["FIELD_ID"]).to_zarr(out, mode="w", compute=True)
    return out


@pytest.fixture(scope="module")
def truth(uv_ms):
    """Rows of the MS: [(integration, a1, a2, spw, u, v, flagged channels)].
    Integrations by index: the frames give time in UNIX seconds, the MS in
    MJD seconds."""
    from arcae.lib.arrow_tables import Table
    tab = Table.from_filename(uv_ms)
    try:
        t = np.asarray(tab.getcol("TIME"))
        a1 = np.asarray(tab.getcol("ANTENNA1"))
        a2 = np.asarray(tab.getcol("ANTENNA2"))
        dd = np.asarray(tab.getcol("DATA_DESC_ID"))
        uvw = np.asarray(tab.getcol("UVW"))
    finally:
        tab.close()
    k = np.searchsorted(np.unique(t), t)
    return [(int(k[i]), int(a1[i]), int(a2[i]), int(dd[i]), float(uvw[i, 0]),
             float(uvw[i, 1]), _flagged(k[i], a1[i], a2[i], dd[i])) for i in range(len(t))]


def _open(kind, uv_ms, uv_ps):
    if kind == "msv2":
        from cubevis.toolbox.visplot.data.msv2_backend import MSv2Backend
        b = MSv2Backend(uv_ms)
    else:
        from cubevis.toolbox.visplot.data.msv4_backend import MSv4Backend
        b = MSv4Backend(uv_ps)
    b.open()
    return b


@pytest.fixture(params=["msv2", "msv4"])
def backend(request, uv_ms, uv_ps):
    b = _open(request.param, uv_ms, uv_ps)
    yield b
    b.close()


def _cached(b, x, key, sel, view="effective"):
    """The scatter's frame as the panel draws it (cached raw frames)."""
    from cubevis.toolbox.visplot.data.reader import _FlagViewContext
    with _FlagViewContext(view):
        return b._query_columns_cached_raw(x, [key], sel, b._frame_cache_obj(), None)[key]


def _legacy(b, x, key, sel, view="effective"):
    """The frame from the per-flag-state path (no raw frames)."""
    from cubevis.toolbox.visplot.data.reader import _FlagViewContext
    with _FlagViewContext(view):
        return b._query_columns_raw(x, [key], sel)[key]


def _ant(name):
    return int(str(name).split("-")[-1])


def _expected(truth, lam=True, view="effective"):
    """{(time, a1, a2, freq): (x, y)} of the samples drawn in *view*."""
    out = {}
    for t, a1, a2, spw, u, v, fl in truth:
        for c, f in enumerate(FREQS[spw]):
            drawn = (c in fl) if view == "flagged" else (c not in fl)
            if not drawn:
                continue
            s = f / C if lam else 1.0
            out[(t, a1, a2, round(float(f)))] = (u * s, v * s)
    return out


def _tidx(df, ref=None):
    """Integration index of each row: the rank of its time among *ref*'s
    times (default: the frame's own -- only right when every integration
    has a row)."""
    t = np.round(df["time"].to_numpy(np.float64), 3)
    ut = np.unique(t if ref is None else np.round(np.asarray(ref, np.float64), 3))
    return np.searchsorted(ut, t)


def _got(df):
    return {(int(k), _ant(n1), _ant(n2), round(float(f))): (float(x), float(y))
            for k, n1, n2, f, x, y in zip(_tidx(df), df["baseline_antenna1_name"],
                                          df["baseline_antenna2_name"], df["frequency"],
                                          df["x"], df["y"])}


def _same(got, want):
    assert set(got) == set(want)
    for k, (x, y) in want.items():
        assert got[k][0] == pytest.approx(x, rel=1e-9), k
        assert got[k][1] == pytest.approx(y, rel=1e-9), k


# ---------------------------------------------------------------------------
# 1. Vocabulary
# ---------------------------------------------------------------------------

class TestVocabulary:

    def test_axes(self):
        assert Axis.U_LAMBDA.unit == Axis.V_LAMBDA.unit == "λ"
        assert Axis.U_LAMBDA.label == "U" and Axis.V_LAMBDA.label == "V"
        assert UV_PLANE_AXES == {Axis.U, Axis.V, Axis.U_LAMBDA, Axis.V_LAMBDA}

    def test_dropdowns_offer_them_on_both_axes(self):
        from cubevis.toolbox.visplot import visibility_plotter as vp
        for opts in (vp._SCATTER_X_OPTIONS, vp._SCATTER_Y_OPTIONS):
            names = [n for n, _ in opts]
            assert {"U", "V", "U_LAMBDA", "V_LAMBDA"} <= set(names)


# ---------------------------------------------------------------------------
# 2 + 3. Values and flags, both backends, both frame paths
# ---------------------------------------------------------------------------

class TestValues:

    @pytest.mark.parametrize("path", [_cached, _legacy])
    def test_wavelengths_per_channel(self, backend, truth, path):
        df = path(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), SelectionSpec(correlation=["XX"]))
        _same(_got(df), _expected(truth, lam=True))

    @pytest.mark.parametrize("path", [_cached, _legacy])
    def test_metres_on_both_axes(self, backend, truth, path):
        df = path(backend, Axis.U, (Axis.V, "YY"), SelectionSpec(correlation=["YY"]))
        _same(_got(df), _expected(truth, lam=False))

    @pytest.mark.parametrize("path", [_cached, _legacy])
    def test_flagged_view_draws_exactly_the_flagged(self, backend, truth, path):
        df = path(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"),
                  SelectionSpec(correlation=["XX"]), view="flagged")
        want = _expected(truth, view="flagged")
        assert len(want) == 6
        _same(_got(df), want)

    def test_v_as_y_against_amplitude_x(self, backend):
        """U / V as Y on MSv4 raised NotImplementedError before this slice."""
        df = _legacy(backend, Axis.TIME, (Axis.V, "XX"), SelectionSpec(correlation=["XX"]))
        assert len(df) and np.isfinite(df["y"]).all()

    def test_single_dish_refused(self):
        from cubevis.toolbox.visplot.data.msv4_backend import MSv4Backend

        class _SD(MSv4Backend):
            is_single_dish = True
        b = _SD.__new__(_SD)
        with pytest.raises(NotImplementedError):
            b._uv_plane(None, Axis.U_LAMBDA)


# ---------------------------------------------------------------------------
# 4. Averaging over a window's channels
# ---------------------------------------------------------------------------

class TestAveraging:

    def test_one_point_per_baseline_integration_and_window(self, backend, truth):
        sel = SelectionSpec(correlation=["XX"], avg_chan="all")
        df = _cached(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), sel)
        want = {}
        for t, a1, a2, spw, u, v, fl in truth:
            keep = [f for c, f in enumerate(FREQS[spw]) if c not in fl]
            if not keep:
                continue
            fm = float(np.mean(keep))
            want[(t, a1, a2, spw)] = (u * fm / C, v * fm / C, len(keep))
        got = {(int(k), _ant(n1), _ant(n2), int(f > 5e9)): (x, y, n)
               for k, n1, n2, f, x, y, n in zip(_tidx(df), df["baseline_antenna1_name"],
                                                df["baseline_antenna2_name"], df["frequency"],
                                                df["x"], df["y"], df["avg_n"])}
        assert set(got) == set(want)
        assert len(got) == NTIME * 6 * 2 - 1        # window 0 of one row fully flagged
        for k, (x, y, n) in want.items():
            assert got[k][0] == pytest.approx(x, rel=1e-9)
            assert got[k][1] == pytest.approx(y, rel=1e-9)
            assert got[k][2] == n

    def test_no_visibility_frames_read(self, backend, monkeypatch):
        """The uv positions average their own values: Real / Imaginary
        frames are not asked for."""
        asked = []
        orig = type(backend)._raw_frames

        def spy(self, xaxis, yaxes, selection, cache=None):
            asked.extend(k[0] for k in yaxes)
            return orig(self, xaxis, yaxes, selection, cache=cache)
        monkeypatch.setattr(type(backend), "_raw_frames", spy)
        sel = SelectionSpec(correlation=["XX"], avg_chan="all")
        _cached(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), sel)
        assert asked and set(asked) == {Axis.V_LAMBDA}

    def test_averaging_helpers(self):
        from cubevis.toolbox.visplot.data import _scatter_average as sa
        for a in UV_PLANE_AXES:
            assert sa.averages(a) and not sa.needs_complex(a)
        assert sa.needs_complex(Axis.AMPLITUDE)
        assert Axis.U not in sa.AVERAGED_QUANTITIES


# ---------------------------------------------------------------------------
# 5. Flag boxes in the uv plane
# ---------------------------------------------------------------------------

def _box_request(sel, x_axis, y_axis, x, y, eps, **kw):
    return dict(flag=True, selection=sel, kind="scatter", x_axis=x_axis.name,
                x0=x - eps, x1=x + eps, y0=y - eps, y1=y + eps,
                layers=[{"y_axis": y_axis.name, "polarization": "XX"}], **kw)


class TestFlagBoxes:

    @pytest.mark.parametrize("force_ms", [False, True])
    def test_box_round_one_point(self, backend, truth, force_ms):
        from cubevis.toolbox.visplot import flag_engine as fe
        # Baseline 2-3, integration 3, window 1, channel 2: one sample
        t, a1, a2, spw, u, v, fl = [r for r in truth if r[1:4] == (2, 3, 1)][3]
        f = FREQS[1][2]
        sel = SelectionSpec(correlation=["XX"])
        _cached(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), sel)   # what a Plot reads
        req = _box_request(sel, Axis.U_LAMBDA, Axis.V_LAMBDA, u * f / C, v * f / C, 1e-3,
                           force_ms=force_ms)
        out = fe.evaluate_request(backend, req)
        assert out["delta"] is not None, out["warnings"]
        assert out["counts"]["n_matched"] == 1

    @pytest.mark.parametrize("force_ms", [False, True])
    def test_box_on_metres(self, backend, truth, force_ms):
        """The MS path called _lazy_quantity without ds and raised."""
        from cubevis.toolbox.visplot import flag_engine as fe
        t, a1, a2, spw, u, v, fl = [r for r in truth if r[1:4] == (2, 3, 1)][3]
        sel = SelectionSpec(correlation=["XX"])
        _cached(backend, Axis.U, (Axis.V, "XX"), sel)
        req = _box_request(sel, Axis.U, Axis.V, u, v, 1e-3, force_ms=force_ms)
        out = fe.evaluate_request(backend, req)
        # One (u, v) in metres is every channel of the integration, in
        # both windows (they share the row's UVW): metres do not tell
        # the windows apart, wavelengths do.
        assert out["counts"]["n_matched"] == 2 * NCHAN

    def test_box_on_averaged_points_takes_the_samples_behind(self, backend, truth):
        from cubevis.toolbox.visplot import flag_engine as fe
        t, a1, a2, spw, u, v, fl = [r for r in truth if r[1:4] == (2, 3, 0)][2]
        fm = float(np.mean(FREQS[0]))
        sel = SelectionSpec(correlation=["XX"], avg_chan="all")
        _cached(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), sel)
        req = _box_request(sel, Axis.U_LAMBDA, Axis.V_LAMBDA, u * fm / C, v * fm / C, 1e-3)
        out = fe.evaluate_request(backend, req)
        assert out["counts"]["n_matched"] == NCHAN


# ---------------------------------------------------------------------------
# 6. The preset
# ---------------------------------------------------------------------------

class TestPreset:

    def test_table(self):
        from cubevis.toolbox.visplot import visibility_plotter as vp
        assert vp._PRESETS["uvcoverage"] == (Axis.BASELINE, Axis.TIME, Axis.AMPLITUDE,
                                              Axis.U_LAMBDA, Axis.V_LAMBDA, "side")
        assert vp._PRESET_SETS["uvcoverage"] == (("panel1_sat_sel", "off"),
                                                  ("panel1_sac_sel", "all"))
        assert vp._PRESET_COLORIZE["uvcoverage"] == "BASELINE"
        assert any("uvcoverage" in names for _t, names in vp._VIEW_GROUPS)
        assert [b[0] for b in vp._PRESET_BUTTONS].count("uvcoverage") == 1

    def test_constructor(self, uv_ms):
        from cubevis.toolbox.visplot import VisibilityPlotter
        p = VisibilityPlotter(ms=uv_ms, preset="uvcoverage", correlation="XX")
        try:
            assert p._scatter_avg_chan == "all" and p._scatter_avg_time == "off"
            assert p._layout == "side"
        finally:
            p.close()

    def test_explicit_averaging_wins(self, uv_ms):
        from cubevis.toolbox.visplot import VisibilityPlotter
        p = VisibilityPlotter(ms=uv_ms, preset="uvcoverage", correlation="XX",
                              scatter_avg_chan=2)
        try:
            assert p._scatter_avg_chan == 2
        finally:
            p.close()

    def test_button_colors_by_baseline_and_averages(self, uv_ms):
        from cubevis.toolbox.visplot import VisibilityPlotter, visibility_plotter as vp
        p = VisibilityPlotter(ms=uv_ms, correlation="XX")
        try:
            i = [b[0] for b in vp._PRESET_BUTTONS].index("uvcoverage")
            code = p._preset_js_objects[i].code
            assert "h.mode_group.active = 1" in code
            assert "h.axis_select.value = 'BASELINE'" in code
            assert "panel1_sac_sel.value = 'all'" in code
            assert "panel1_sx_sel.value = 'U_LAMBDA'" in code
            assert "panel1_sy_sel.value = 'V_LAMBDA'" in code
        finally:
            p.close()

    def test_help_has_its_anchor(self):
        import pathlib
        from cubevis.toolbox.visplot import visibility_plotter as vp
        text = [b[3] for b in vp._PRESET_BUTTONS if b[0] == "uvcoverage"][0]
        assert isinstance(text, tuple) and text[1] == "vp-preset-uvcoverage"
        root = pathlib.Path(vp.__file__).resolve().parents[3]
        doc = root / "docs" / "source" / "applications" / "visplot_help.md"
        if doc.exists():
            assert "(vp-preset-uvcoverage)=" in doc.read_text()


# ---------------------------------------------------------------------------
# 7. Labels
# ---------------------------------------------------------------------------

class TestLabels:

    def test_wavelength_prefixes(self):
        from cubevis.toolbox.gridplot.tick_format import si_prefix, si_scale
        assert si_prefix(-3.2e8, 2e8, "λ") == (1e6, "Mλ")
        assert si_prefix(0, 4.0e3, "λ") == (1e3, "kλ")
        assert si_prefix(0, 2.0e10, "λ") == (1e9, "Gλ")
        assert si_prefix(0, 0.5, "λ") == (1.0, "λ")       # never mλ
        assert si_scale(0.3, "λ") == (0.3, "λ")
        assert si_scale(-2.5e7, "λ") == (-25.0, "Mλ")
        assert si_prefix(0, 30.0, "deg") == (1.0, "deg")             # unchanged

    def test_averaged_title_says_mean(self):
        from cubevis.toolbox.visplot.data._scatter_average import ScatterAverage
        avg = ScatterAverage("off", "all", "vector")
        assert avg.describe() == "vector avg: all channels"
        assert avg.describe(plain=True) == "mean: all channels"


# ===========================================================================
# Slice 2 (2026-12-12): the window-level read, mirror points, equal scales
# ===========================================================================

def _win(b, x, key, sel, view="effective"):
    """The frame a uv plot draws, through the panel's own cached path (the
    view both in the selection and as the context, as LocalVisibilityReader
    sets it)."""
    import dataclasses
    from cubevis.toolbox.visplot.data.reader import _FlagViewContext
    sel = dataclasses.replace(sel, flag_view=view)
    with _FlagViewContext(view):
        return b._query_columns_cached(x, [key], sel)[key]


def _win_got(df, ref=None):
    return {(int(k), _ant(n1), _ant(n2), int(f > 5e9)): (float(x), float(y), int(n))
            for k, n1, n2, f, x, y, n in zip(_tidx(df, ref), df["baseline_antenna1_name"],
                                             df["baseline_antenna2_name"], df["frequency"],
                                             df["x"], df["y"], df["avg_n"])}


def _win_want(truth, view="effective", lam=True):
    """{(k, a1, a2, spw): (x, y, channels drawn)} at the windows' mean
    frequency (of the selected channels, flagged or not)."""
    out = {}
    for t, a1, a2, spw, u, v, fl in truth:
        n = len(fl) if view == "flagged" else NCHAN - len(fl)
        if n == 0:
            continue
        s = float(np.mean(FREQS[spw])) / C if lam else 1.0
        out[(t, a1, a2, spw)] = (u * s, v * s, n)
    return out


def _same_win(got, want):
    assert set(got) == set(want)
    for k, (x, y, n) in want.items():
        assert got[k][0] == pytest.approx(x, rel=1e-9), k
        assert got[k][1] == pytest.approx(y, rel=1e-9), k
        assert got[k][2] == n, k


def _uvsel(**kw):
    return SelectionSpec(correlation=["XX"], avg_chan="all", **kw)


class TestWindowMode:

    def test_mode_rule(self):
        from cubevis.toolbox.visplot.data import _uv_coverage as uvc
        on = _uvsel()
        assert uvc.window_mode(Axis.U_LAMBDA, [Axis.V_LAMBDA], on)
        assert uvc.window_mode(Axis.U, [Axis.V, Axis.V], on)
        assert not uvc.window_mode(Axis.U_LAMBDA, [Axis.AMPLITUDE], on)
        assert not uvc.window_mode(Axis.TIME, [Axis.V_LAMBDA], on)
        assert not uvc.window_mode(Axis.U_LAMBDA, [Axis.V_LAMBDA],
                                   SelectionSpec(avg_chan=2))
        # Slice 3: time averaging stays at window level.
        assert uvc.window_mode(Axis.U_LAMBDA, [Axis.V_LAMBDA],
                               SelectionSpec(avg_chan="all", avg_time="scan"))
        assert uvc.window_mode(Axis.U_LAMBDA, [Axis.V_LAMBDA],
                               SelectionSpec(avg_chan="all", avg_time=60))
        assert not uvc.window_mode(Axis.U_LAMBDA, [Axis.V_LAMBDA],
                                   SelectionSpec(avg_chan=4, avg_time=60))

    @pytest.mark.parametrize("lam", [True, False])
    def test_one_point_per_window(self, backend, truth, lam):
        x, y = (Axis.U_LAMBDA, Axis.V_LAMBDA) if lam else (Axis.U, Axis.V)
        df = _win(backend, x, (y, "XX"), _uvsel())
        want = _win_want(truth, lam=lam)
        assert len(want) == NTIME * 6 * 2 - 1      # window 0 of one row fully flagged
        _same_win(_win_got(df), want)

    def test_flagged_view(self, backend, truth):
        ref = _win(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), _uvsel())["time"]
        df = _win(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), _uvsel(), view="flagged")
        want = _win_want(truth, view="flagged")
        assert len(want) == 2                       # one row, both windows
        _same_win(_win_got(df, ref), want)

    def test_reads_no_sample_frames(self, backend, monkeypatch):
        called = []
        cls = type(backend)
        for name in ("_query_columns_raw", "_raw_frames"):
            orig = getattr(cls, name)
            monkeypatch.setattr(cls, name, (lambda n, o: lambda self, *a, **k:
                                            (called.append(n), o(self, *a, **k))[1])(name, orig))
        _win(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"),
             _uvsel(cache_generation=101))
        assert called == []

    def test_pending_flag_takes_the_point(self, backend, truth):
        """A Flag box on a window point, installed as pending: the point
        goes in the effective view and shows in the flagged view."""
        from cubevis.toolbox.visplot import flag_engine as fe
        t, a1, a2, spw, u, v, fl = [r for r in truth if r[1:4] == (1, 2, 1)][4]
        s = float(np.mean(FREQS[1])) / C
        sel = _uvsel(uv_mirror=False)
        out = fe.evaluate_request(backend, _box_request(sel, Axis.U_LAMBDA, Axis.V_LAMBDA,
                                                        u * s, v * s, 1e-3))
        assert out["counts"]["n_matched"] == NCHAN
        ref = _win(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), _uvsel())["time"]
        try:
            backend.set_pending_flags([out["delta"]], version=7)
            sel7 = _uvsel(pending_version=7)
            eff = _win_got(_win(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), sel7))
            fla = _win_got(_win(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), sel7,
                                view="flagged"), ref)
            assert (t, a1, a2, spw) not in eff
            assert fla[(t, a1, a2, spw)][2] == NCHAN
            assert len(eff) == NTIME * 6 * 2 - 2
        finally:
            backend.set_pending_flags([], version=0)

    def test_unflag_box_takes_the_flagged_channels(self, backend, truth):
        from cubevis.toolbox.visplot import flag_engine as fe
        t, a1, a2, spw, u, v, fl = [r for r in truth if r[1:4] == (0, 1, 1)][0]
        s = float(np.mean(FREQS[1])) / C
        req = _box_request(_uvsel(), Axis.U_LAMBDA, Axis.V_LAMBDA, u * s, v * s, 1e-3)
        req["flag"] = False
        out = fe.evaluate_request(backend, req)
        assert out["counts"]["n_matched"] == len(fl) == 2

    def test_infotool_agrees_with_the_flag_box(self, backend, truth):
        from cubevis.toolbox.visplot import flag_engine as fe
        t, a1, a2, spw, u, v, fl = [r for r in truth if r[1:4] == (0, 1, 1)][0]
        s = float(np.mean(FREQS[1])) / C
        req = _box_request(_uvsel(), Axis.U_LAMBDA, Axis.V_LAMBDA, u * s, v * s, 1e-3)
        got = fe.probe_region(backend, req)
        assert got["flag_n"] == NCHAN - len(fl) and got["unflag_n"] == len(fl)


class TestMirror:

    def test_default_on_and_not_in_any_cache_key(self):
        from cubevis.toolbox.visplot.data.reader import _selection_fingerprint
        assert SelectionSpec().uv_mirror is True
        assert SelectionSpec(uv_mirror=False).copy().uv_mirror is False
        assert (_selection_fingerprint(SelectionSpec(uv_mirror=False))
                == _selection_fingerprint(SelectionSpec()))

    def test_mirror_frame(self):
        import pandas as pd
        from cubevis.toolbox.visplot.data._uv_coverage import mirror_frame
        df = pd.DataFrame({"x": [1.0, 2.0], "y": [3.0, -4.0], "baseline_id": [5, 6]})
        df.attrs["extent"] = (1.0, 2.0, -4.0, 3.0)
        out = mirror_frame(df)
        assert out["x"].tolist() == [1.0, 2.0, -1.0, -2.0]
        assert out["y"].tolist() == [3.0, -4.0, -3.0, 4.0]
        assert out["baseline_id"].tolist() == [5, 6, 5, 6]
        assert "extent" not in out.attrs and df["x"].tolist() == [1.0, 2.0]

    @pytest.mark.parametrize("window", [True, False])
    def test_box_on_a_mirror_point(self, backend, truth, window):
        from cubevis.toolbox.visplot import flag_engine as fe
        t, a1, a2, spw, u, v, fl = [r for r in truth if r[1:4] == (2, 3, 1)][3]
        f = float(np.mean(FREQS[1])) if window else FREQS[1][2]
        mk = (lambda **kw: _uvsel(**kw)) if window else \
             (lambda **kw: SelectionSpec(correlation=["XX"], **kw))
        x, y = -u * f / C, -v * f / C
        for force_ms in ((False,) if window else (False, True)):
            on = fe.evaluate_request(backend, _box_request(
                mk(), Axis.U_LAMBDA, Axis.V_LAMBDA, x, y, 1e-3, force_ms=force_ms))
            assert on["counts"]["n_matched"] == (NCHAN if window else 1)
            assert fe._MIRROR_NOTE in on["delta"]["provenance"]
            off = fe.evaluate_request(backend, _box_request(
                mk(uv_mirror=False), Axis.U_LAMBDA, Axis.V_LAMBDA, x, y, 1e-3,
                force_ms=force_ms))
            assert off["delta"] is None

    def test_query_columns_draws_both_halves(self, backend):
        from cubevis.toolbox.visplot.data.reader import ScatterLayerSpec
        lyr = [ScatterLayerSpec(y_axis=Axis.V_LAMBDA, polarization="XX", cmap=("#000000", "#ffffff"))]
        on = backend.query_columns(Axis.U_LAMBDA, lyr, _uvsel(), width=300, height=300)
        off = backend.query_columns(Axis.U_LAMBDA, lyr, _uvsel(uv_mirror=False),
                                    width=300, height=300)
        assert on.layers[0].n_in_view == 2 * off.layers[0].n_in_view > 0

    def test_toggling_reads_nothing(self, backend, monkeypatch):
        from cubevis.toolbox.visplot.data.reader import ScatterLayerSpec
        lyr = [ScatterLayerSpec(y_axis=Axis.V_LAMBDA, polarization="XX", cmap=("#000000", "#ffffff"))]
        n = []
        orig = type(backend)._uv_window_frames
        monkeypatch.setattr(type(backend), "_uv_window_frames",
                            lambda self, *a, **k: (n.append(1), orig(self, *a, **k))[1])
        backend.query_columns(Axis.U_LAMBDA, lyr, _uvsel(cache_generation=55))
        backend.query_columns(Axis.U_LAMBDA, lyr, _uvsel(cache_generation=55,
                                                         uv_mirror=False))
        assert len(n) == 1


class TestEqualScales:

    def test_ranges(self):
        from cubevis.toolbox.visplot.data._uv_coverage import equal_scale_ranges
        xr_, yr_ = equal_scale_ranges((-50.0, 100.0), (-10.0, 30.0), 400, 200)
        assert xr_[0] == -xr_[1] and yr_[0] == -yr_[1]
        assert (xr_[1] - xr_[0]) / 400 == pytest.approx((yr_[1] - yr_[0]) / 200)
        assert yr_[1] == pytest.approx(102.0)           # covers 100 and its mirror

    def test_query_columns_full_extent(self, backend):
        from cubevis.toolbox.visplot.data.reader import ScatterLayerSpec
        lyr = [ScatterLayerSpec(y_axis=Axis.V_LAMBDA, polarization="XX", cmap=("#000000", "#ffffff"))]
        res = backend.query_columns(Axis.U_LAMBDA, lyr, _uvsel(uv_mirror=False),
                                    width=500, height=250)
        (x0, x1), (y0, y1) = res.x_range, res.y_range
        assert x0 == pytest.approx(-x1) and y0 == pytest.approx(-y1)
        assert (x1 - x0) / 500 == pytest.approx((y1 - y0) / 250)

    def test_other_axes_unchanged(self, backend):
        from cubevis.toolbox.visplot.data.reader import ScatterLayerSpec
        lyr = [ScatterLayerSpec(y_axis=Axis.AMPLITUDE, polarization="XX", cmap=("#000000", "#ffffff"))]
        res = backend.query_columns(Axis.U_LAMBDA, lyr, SelectionSpec(correlation=["XX"]),
                                    width=500, height=250)
        assert res.x_range[0] != pytest.approx(-res.x_range[1])


class TestPlotterWiring:
    """The mirror switch from the constructor, panels=[...], the gear
    control, a Plot message and the summary (uvcoverage slice 2)."""

    def test_constructor_and_panels(self, uv_ms):
        from cubevis.toolbox.visplot import VisibilityPlotter
        p = VisibilityPlotter(ms=uv_ms, preset="uvcoverage", correlation="XX",
                              scatter_uv_mirror=False)
        try:
            assert p._slots[1].scatter.uv_mirror is False
            sw = p._panel_axis_widgets[p._slots[1].id]["scatter"]
            assert sw["mirror_cb"].active is False
        finally:
            p.close()
        p = VisibilityPlotter(ms=uv_ms, preset="uvcoverage", correlation="XX",
                              panels=[{}, {"scatter_uv_mirror": False}])
        try:
            assert p._slots[1].scatter.uv_mirror is False
        finally:
            p.close()
        with pytest.raises(ValueError):
            VisibilityPlotter(ms=uv_ms, correlation="XX", scatter_uv_mirror="yes")

    def test_default_on_and_control_shown_only_for_uv(self, uv_ms):
        from cubevis.toolbox.visplot import VisibilityPlotter
        p = VisibilityPlotter(ms=uv_ms, preset="uvcoverage", correlation="XX")
        q = VisibilityPlotter(ms=uv_ms, preset="radplot", correlation="XX")
        try:
            assert p._slots[1].scatter.uv_mirror is True
            sw = p._panel_axis_widgets[p._slots[1].id]["scatter"]
            assert sw["mirror_cb"].active is True
            assert sw["mirror_box"].visible
            qw = q._panel_axis_widgets[q._slots[1].id]["scatter"]
            assert not qw["mirror_box"].visible
        finally:
            p.close(); q.close()

    def test_plot_message_switches_it(self, uv_ms):
        import asyncio
        from cubevis.toolbox.visplot import VisibilityPlotter
        p = VisibilityPlotter(ms=uv_ms, preset="uvcoverage", correlation="XX")
        try:
            b = p._slots[1]
            msg = {"panels": {b.id: {"kind": "scatter", "x": "U_LAMBDA", "y": "V_LAMBDA",
                                     "avg_time": "off", "avg_chan": "all",
                                     "averaging": "vector", "uv_mirror": False,
                                     "w": 400, "h": 400}}}
            resp = asyncio.run(p._handle_plot(msg))
            assert resp["panels"][b.id]["equal_scale"] is True
            assert b.scatter.uv_mirror is False
            assert b.scatter._with_stat_settings(p._selection).uv_mirror is False
            from cubevis.toolbox.visplot.plot_summary import _slot_settings
            assert _slot_settings(p, b).get("scatter_uv_mirror") is False
        finally:
            p.close()

    def test_payload_js(self, uv_ms):
        from cubevis.toolbox.visplot import visibility_plotter as vp
        assert "uv_mirror: smir_cb ? !!smir_cb.active : null" in vp._PANEL_PAYLOAD_JS
        assert "sw.mirror_cb" in vp._PANEL_APPLY_JS
        assert "function cvEqualScale(" in vp._APPLY_PANEL_JS
        assert "p.equal_scale ? cvEqualScale(" in vp._APPLY_PANEL_JS

    def test_equal_scale_only_for_uv(self, uv_ms):
        import asyncio
        from cubevis.toolbox.visplot import VisibilityPlotter
        p = VisibilityPlotter(ms=uv_ms, preset="radplot", correlation="XX")
        try:
            b = p._slots[1]
            msg = {"panels": {b.id: {"kind": "scatter", "x": "UVDIST", "y": "AMPLITUDE",
                                     "w": 400, "h": 400}}}
            resp = asyncio.run(p._handle_plot(msg))
            assert resp["panels"][b.id]["equal_scale"] is False
        finally:
            p.close()



# ===========================================================================
# Slice 3 (2026-12-12): time averaging at window level, the uv readout
# ===========================================================================

#: Integrations of each time window: 8 s integrations, scans 0-3 and 4-5.
_TWINS = {"scan": [(0, 1, 2, 3), (4, 5)], 24: [(0, 1, 2), (3,), (4, 5)],
          16: [(0, 1), (2, 3), (4, 5)]}


def _twin_want(truth, avg, view="effective"):
    """{(window, a1, a2, spw): (x, y, channels drawn)}: the plain mean of
    the window positions over ALL integrations of the time window, drawn
    when any of their channels is drawn."""
    of = {k: w for w, ks in enumerate(_TWINS[avg]) for k in ks}
    acc = {}
    for t, a1, a2, spw, u, v, fl in truth:
        n = len(fl) if view == "flagged" else NCHAN - len(fl)
        s = float(np.mean(FREQS[spw])) / C
        e = acc.setdefault((of[t], a1, a2, spw), [[], [], 0])
        e[0].append(u * s)
        e[1].append(v * s)
        e[2] += n
    return {k: (float(np.mean(xs)), float(np.mean(ys)), n)
            for k, (xs, ys, n) in acc.items() if n > 0}


def _twin_got(df, avg, ref):
    """Rows keyed by time window: the window holding the row's mean time
    (*ref*: every integration's time, in the frame's time base)."""
    ut = np.unique(np.round(np.asarray(ref, np.float64), 3))
    mids = [float(np.mean(ut[list(ks)])) for ks in _TWINS[avg]]
    w = [int(np.argmin(np.abs(np.asarray(mids) - t)))
         for t in df["time"].to_numpy(np.float64)]
    for wi, t in zip(w, df["time"].to_numpy(np.float64)):
        assert t == pytest.approx(mids[wi], abs=1e-3)
    return {(wi, _ant(n1), _ant(n2), int(f > 5e9)): (float(x), float(y), int(n))
            for wi, n1, n2, f, x, y, n in zip(w, df["baseline_antenna1_name"],
                                             df["baseline_antenna2_name"], df["frequency"],
                                             df["x"], df["y"], df["avg_n"])}


class TestTimeWindows:

    @pytest.mark.parametrize("avg", ["scan", 24, 16])
    def test_points(self, backend, truth, avg):
        ref = _win(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), _uvsel())["time"]
        df = _win(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), _uvsel(avg_time=avg))
        want = _twin_want(truth, avg)
        assert len(df) == len(want) == len(_TWINS[avg]) * 6 * 2
        _same_win(_twin_got(df, avg, ref), want)

    def test_flagged_view(self, backend, truth):
        ref = _win(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), _uvsel())["time"]
        df = _win(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"), _uvsel(avg_time=24),
                  view="flagged")
        want = _twin_want(truth, 24, view="flagged")
        assert len(want) == 2                       # the first window, both spws
        _same_win(_twin_got(df, 24, ref), want)

    def test_reads_no_sample_frames(self, backend, monkeypatch):
        called = []
        cls = type(backend)
        for name in ("_query_columns_raw", "_raw_frames", "averaged_view"):
            orig = getattr(cls, name)
            monkeypatch.setattr(cls, name, (lambda n, o: lambda self, *a, **k:
                                            (called.append(n), o(self, *a, **k))[1])(name, orig))
        _win(backend, Axis.U_LAMBDA, (Axis.V_LAMBDA, "XX"),
             _uvsel(avg_time="scan", cache_generation=102))
        assert called == []

    @pytest.mark.parametrize("mirror", [False, True])
    def test_box_takes_the_time_window(self, backend, truth, mirror):
        """A box round an averaged point flags every channel of every
        integration behind it (the unflagged ones: Flag); on the mirror
        point too."""
        from cubevis.toolbox.visplot import flag_engine as fe
        x, y, n = _twin_want(truth, 24)[(0, 1, 2, 1)]
        sgn = -1.0 if mirror else 1.0
        req = _box_request(_uvsel(avg_time=24, uv_mirror=mirror), Axis.U_LAMBDA,
                           Axis.V_LAMBDA, sgn * x, sgn * y, 1e-3)
        out = fe.evaluate_request(backend, req)
        assert out["counts"]["n_matched"] == n == 3 * NCHAN
        got = fe.probe_region(backend, req)
        assert got["flag_n"] == 3 * NCHAN and got["unflag_n"] == 0

    def test_box_on_partly_flagged_window(self, backend, truth):
        from cubevis.toolbox.visplot import flag_engine as fe
        x, y, n = _twin_want(truth, 24)[(0, 0, 1, 1)]
        req = _box_request(_uvsel(avg_time=24), Axis.U_LAMBDA, Axis.V_LAMBDA, x, y, 1e-3)
        assert fe.evaluate_request(backend, req)["counts"]["n_matched"] == 3 * NCHAN - 2
        req["flag"] = False
        assert fe.evaluate_request(backend, req)["counts"]["n_matched"] == 2

    def test_bins_follow_group_rows(self):
        """time_bins makes the windows _scatter_average.group_rows makes."""
        from cubevis.toolbox.visplot.data import _uv_coverage as uvc
        t = np.array([0.0, 8, 16, 24, 32, 40, 100, 108, 116])
        scan = np.array(["1"] * 6 + ["2"] * 3)
        ds = xr.Dataset(coords={"time": t, "scan_name": ("time", scan)})
        assert uvc.time_bins(ds, "scan").tolist() == [0] * 6 + [1] * 3
        assert uvc.time_bins(ds, 24).tolist() == [0, 0, 0, 1, 1, 1, 2, 2, 2]
        # Without scans: gap-free runs.
        ds2 = xr.Dataset(coords={"time": t})
        assert uvc.time_bins(ds2, "scan").tolist() == [0] * 6 + [1] * 3


class TestUvReadout:

    def _scatter(self, x_range=(-200e6, 200e6), y_range=(-150e6, 150e6)):
        from cubevis.toolbox.visplot.visibility_scatter import VisibilityScatter, ScatterLayer
        sc = VisibilityScatter.__new__(VisibilityScatter)
        sc._x_dim = Axis.U_LAMBDA
        sc._layers = [ScatterLayer(Axis.V_LAMBDA, "LL"), ScatterLayer(Axis.V_LAMBDA, "RR")]
        sc._x_range, sc._y_range = x_range, y_range
        return sc

    def test_one_pair_in_axis_units(self):
        sc = self._scatter()
        txt = sc._uv_reading_html(12.34e6, -45.67e6, 6e6, 6e6,
                                  [("LL", 1.0), ("RR", None)])
        assert txt.startswith("<b>U, V:</b> \u224812, \u221246 M\u03bb")
        assert "<b>Corr:</b> LL, RR <i>&mdash;</i>" in txt
        assert "V LL" not in txt

    def test_digits_follow_the_cell(self):
        sc = self._scatter()
        txt = sc._uv_reading_html(12.34e6, -0.01e6, 0.05e6, 0.05e6, [("LL", 1.0)])
        assert "\u224812.34, 0.00 M\u03bb" in txt or "\u224812.34, \u22120.01 M\u03bb" in txt

    def test_metres(self):
        sc = self._scatter((-8e6, 8e6), (-8e6, 8e6))
        sc._x_dim = Axis.U
        txt = sc._uv_reading_html(1.5e6, 2.5e6, 2e5, 2e5, [("LL", 1.0)])
        # The axis prefix for the extent (8000 km -> Mm), as the axes.
        assert "\u22481.5, 2.5 Mm" in txt

    def test_live_probe(self, uv_ms):
        """Hovering a point of a real uv panel: one U, V pair, both
        correlations listed, no per-layer V reading."""
        from cubevis.toolbox.visplot.data.msv2_backend import MSv2Backend
        from cubevis.toolbox.visplot.visibility_scatter import VisibilityScatter, ScatterLayer
        b = MSv2Backend(uv_ms)
        b.open()
        try:
            vs = VisibilityScatter(
                backend=b, selection=SelectionSpec(avg_chan="all"), x_axis=Axis.U_LAMBDA,
                layers=[ScatterLayer(y_axis=Axis.V_LAMBDA, polarization="XX"),
                        ScatterLayer(y_axis=Axis.V_LAMBDA, polarization="YY")],
                width=400, height=400)
            # Centres of the coarse hover cells that hold data (lit image
            # pixels of a sparse plot are spread round the points).
            g = vs._layer_id_grid[0]
            H, W = g["value"].shape
            fy, fx = np.nonzero(np.isfinite(g["value"]))
            hits = 0
            for py, px in zip(fy, fx):
                x = g["x_range"][0] + (px + 0.5) * (g["x_range"][1] - g["x_range"][0]) / W
                y = g["y_range"][0] + (py + 0.5) * (g["y_range"][1] - g["y_range"][0]) / H
                r = vs._handle_probe({"x": x, "y": y})
                if r["probe"].get("status") != "ok":
                    continue
                hits += 1
                lab = r["label"]
                assert lab.startswith("<b>U, V:</b> \u2248")
                assert "<b>Corr:</b> XX" in lab and "YY" in lab
                assert "V_LAMBDA" not in lab and "<b>V XX" not in lab
            assert hits
        finally:
            b.close()


class TestFreqMatch:
    """The hover's nearest-channel fallback stays in the window whose band
    holds the cell (slice 3: it took the nearest channel of EVERY window,
    so a uv point at one window's mean frequency read as a range across
    all of them)."""

    def _plot(self):
        from cubevis.toolbox.visplot.visibility_plot import VisibilityPlot
        from cubevis.toolbox.visplot.data.reader import IdentityTables, SpwInfo
        tables = IdentityTables(scans=(), baseline_antennas={}, spws=(
            SpwInfo(0, FREQS[0], 1e8), SpwInfo(1, FREQS[1], 1e8)))
        p = VisibilityPlot.__new__(VisibilityPlot)
        p._ensure_identity_tables = lambda polarization=None: tables
        return p

    def test_mean_of_one_window(self):
        got = self._plot()._match_identity(freq_range=(8.15e9, 8.15e9))
        assert got["spw_channels"] in ({1: [1, 1]}, {1: [2, 2]})
        assert 8.0 < got["freq_range_ghz"][0] <= got["freq_range_ghz"][1] < 8.4

    def test_between_windows_matches_none(self):
        got = self._plot()._match_identity(freq_range=(4e9, 4e9))
        assert got["spw_channels"] == {} and got["freq_range_ghz"] is None

    def test_range_unchanged(self):
        got = self._plot()._match_identity(freq_range=(1.05e9, 8.05e9))
        assert got["spw_channels"] == {0: [1, 3], 1: [0, 0]}
