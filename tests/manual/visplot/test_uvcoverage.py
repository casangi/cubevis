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


def _tidx(df):
    """Integration index of each row (times in the order they occur)."""
    t = df["time"].to_numpy(np.float64)
    ut = np.unique(np.round(t, 3))
    return np.searchsorted(ut, np.round(t, 3))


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
