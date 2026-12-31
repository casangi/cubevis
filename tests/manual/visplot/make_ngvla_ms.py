#!/usr/bin/env python3
"""Write a synthetic MSv2 shaped like an ngVLA observation, for benchmarks.

No ngVLA data exist yet, and what sets the ngVLA apart for a visibility
plotter is not a single dimension but the product: ~23 000 baselines (214
antennas) times many channels times short integrations.  VLBA data (10
antennas, 45 baselines) and TW Hya (ALMA, 21 antennas) do not exercise
it.  This writes the baseline count of the ngVLA main array and lets the
rest -- windows, channels, correlations, integrations -- be scaled to what
the disk and the machine allow::

    python make_ngvla_ms.py --size small ngvla_small.ms     # see --list for sizes
    python make_ngvla_ms.py --size medium --nchan 64 ngvla.ms
    python make_ngvla_ms.py --list                          # sizes, rows, samples, disk

What is in it:

* **Antennas**: the main array's layout in outline (after the Rev C
  reference design: 94 in a core about 2 km across, 74 on five spiral
  arms out to ~35 km, 46 at mid baselines out to ~1000 km), 18 m dishes,
  at the VLA site.  Positions are synthetic, not the configuration file;
  ``--nant`` keeps the first N (core first).
* **Time**: scans alternating between a calibrator (field 1,
  ``CALIBRATE_PHASE``) and a target (field 0, ``OBSERVE_TARGET``), with a
  slew gap between scans; UVW follow the Earth's rotation, so uv tracks
  are arcs as in real data.
* **Data**: a resolved source on the target (a point plus a Gaussian that
  the long baselines resolve), a point source on the calibrator; per
  antenna gains with slow phase drifts that grow with distance from the
  core; a bandpass with a ripple and edge roll-off; noise; weak
  cross-hands with four correlations.  A few things to find and flag:
  edge channels flagged, one antenna flagged for one target scan, an
  unflagged narrow-band RFI spike in window 0, and one antenna with a
  phase jump in one scan.

It is written in pieces, so memory stays at a few hundred MB whatever the
size; the disk needs about ``rows x channels x correlations x 9`` bytes
(``--list`` gives it, and the run stops early if the disk is short).
Needs xradio >= 1.3 (its MSv2 test writer, through arcae), like
``tests/ci/make_tiny_ms.py``.  For a Processing Set, convert the result
with xradio's ``convert_msv2_to_processing_set``.
"""
from __future__ import annotations

import argparse
import copy
import math
import shutil
import sys
import time
import warnings
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore")

# name: (nant, nspw, nchan, npol, ntimes) -- ntimes: integrations, 1 s each
SIZES = {
    "tiny":   (214, 1, 8, 2, 30),       # a check that it works: seconds to write
    "small":  (214, 1, 16, 2, 120),     # ~3x TW Hya's samples per frame
    "medium": (214, 2, 32, 2, 300),     # a laptop's disk, not its memory
    "large":  (214, 4, 64, 4, 600),     # a compute node
}
INTERVAL = 1.0                  # s
SCAN_CAL, SCAN_TARGET, SLEW = 20, 60, 10      # integrations / seconds of gap
SPW_BANDWIDTH = 1.0e9           # Hz
FREQ0 = 27.0e9                  # Hz, ngVLA band 4
LAT, LON, HEIGHT = math.radians(34.0784), math.radians(-107.6184), 2124.0
TARGET = ("NGVLA_TARGET", math.radians(150.0), math.radians(20.0))    # name, RA, Dec
CALIB = ("J1000+1815", math.radians(150.1), math.radians(18.25))
C = 299_792_458.0
SIDEREAL = 2 * math.pi / 86164.0905
TARGET_CHUNK = 192 << 20        # bytes of visibilities written at a time


def layout(nant: int, rng) -> tuple:
    """``(names, enu metres (nant, 3), group)``: core, spiral arms, mid
    baselines, in that order, cut to *nant*."""
    pos, names = [], []
    # core: 94 in a disc ~1 km in radius, denser in the middle
    r = 1000.0 * np.sqrt(rng.uniform(0, 1, 94)) ** 1.5
    a = rng.uniform(0, 2 * np.pi, 94)
    pos += list(np.stack([r * np.cos(a), r * np.sin(a)], axis=1))
    names += [f"C{i + 1:03d}" for i in range(94)]
    # five logarithmic spiral arms, 1.3 to 35 km
    for k in range(74):
        arm, step = k % 5, k // 5
        rr = 1300.0 * (35.0 / 1.3) ** (step / 14.0)
        th = 2 * np.pi * arm / 5 + 1.2 * math.log(rr / 1300.0)
        pos.append(np.array([rr * math.cos(th), rr * math.sin(th)]) + rng.normal(0, 150, 2))
        names.append(f"S{k + 1:03d}")
    # mid baselines: 46 at 40 to 1000 km, mostly in the south-west
    rr = 40e3 * (1000 / 40) ** rng.uniform(0, 1, 46)
    a = rng.normal(math.radians(225), math.radians(70), 46)
    pos += list(np.stack([rr * np.cos(a), rr * np.sin(a)], axis=1))
    names += [f"M{i + 1:03d}" for i in range(46)]
    enu = np.zeros((len(pos), 3))
    enu[:, :2] = np.array(pos)
    enu[:, 2] = rng.normal(0, 5, len(pos))
    group = ["core"] * 94 + ["spiral"] * 74 + ["mid"] * 46
    return names[:nant], enu[:nant], group[:nant]


def enu_to_equatorial(enu):
    """Local east-north-up to the equatorial frame (X to the meridian at
    the equator, Y east, Z to the pole), at the site's latitude."""
    e, n, u = enu[..., 0], enu[..., 1], enu[..., 2]
    sl, cl = math.sin(LAT), math.cos(LAT)
    return np.stack([-sl * n + cl * u, e, cl * n + sl * u], axis=-1)


def enu_to_itrf(enu):
    """Approximate ITRF positions (flat Earth about the site): enough for
    the ANTENNA table, not for astrometry."""
    a, f = 6378137.0, 1 / 298.257223563
    e2 = f * (2 - f)
    nrad = a / math.sqrt(1 - e2 * math.sin(LAT) ** 2)
    x0 = (nrad + HEIGHT) * math.cos(LAT) * math.cos(LON)
    y0 = (nrad + HEIGHT) * math.cos(LAT) * math.sin(LON)
    z0 = (nrad * (1 - e2) + HEIGHT) * math.sin(LAT)
    sl, cl, so, co = math.sin(LAT), math.cos(LAT), math.sin(LON), math.cos(LON)
    e, n, u = enu[:, 0], enu[:, 1], enu[:, 2]
    x = x0 - so * e - sl * co * n + cl * co * u
    y = y0 + co * e - sl * so * n + cl * so * u
    z = z0 + cl * n + sl * u
    return np.stack([x, y, z], axis=1)


def schedule(ntimes: int):
    """Per integration: ``(time offset s, scan number, field id)``.  Scans
    alternate calibrator / target, starting and ending on the calibrator
    when there is room."""
    t, out, scan, k = 0.0, [], 0, 0
    while k < ntimes:
        scan += 1
        cal = scan % 2 == 1
        n = min(SCAN_CAL if cal else SCAN_TARGET, ntimes - k)
        for _ in range(n):
            out.append((t, scan, 1 if cal else 0))
            t += INTERVAL
        k += n
        t += SLEW
    return out


def estimate(nant, nspw, nchan, npol, ntimes) -> dict:
    nbl = nant * (nant - 1) // 2
    rows = nbl * nspw * ntimes
    return {"baselines": nbl, "rows": rows, "samples": rows * nchan * npol,
            "disk": rows * (nchan * npol * 9 + 120)}


def _fmt(n: float) -> str:
    for unit in ("", "k", "M", "G", "T"):
        if abs(n) < 1000:
            return f"{n:.3g}{unit}"
        n /= 1000
    return f"{n:.3g}P"


def make(path: str, nant: int, nspw: int, nchan: int, npol: int, ntimes: int,
         seed: int = 20261213, quiet: bool = False) -> str:
    from xradio.testing.measurement_set.msv2_io import gen_test_ms, default_ms_descr
    from xradio._utils._casacore.backend import tables
    table = tables.table

    say = (lambda *a: None) if quiet else (lambda *a: print(*a, flush=True))
    rng = np.random.default_rng(seed)
    names, enu, group = layout(nant, rng)
    nant = len(names)
    a1, a2 = np.triu_indices(nant, 1)
    nbl = a1.size
    sched = schedule(ntimes)
    nint = len(sched)

    # The tables, from xradio's writer: one integration's rows per window,
    # replaced below; the rest of the rows are added as they are written.
    d = copy.deepcopy(default_ms_descr)
    d.update({"nrows_per_ddi": nbl, "nchans": nchan, "npols": npol, "data_cols": ["DATA"],
              "SPECTRAL_WINDOW": {str(i): i for i in range(nspw)},
              "POLARIZATION": {"0": 0},
              "ANTENNA": {str(i): i for i in range(nant)},
              "FIELD": {"0": 0, "1": 1},
              "OBSERVATION": {"0": 0}, "PROCESSOR": {"0": 0}, "SOURCE": {"0": 0, "1": 1},
              "STATE": {"0": {"id": 0, "intent": "OBSERVE_TARGET#ON_SOURCE"},
                        "1": {"id": 1, "intent": "CALIBRATE_PHASE#ON_SOURCE"}}})
    t0w = time.monotonic()
    gen_test_ms(path, descr=d, vlbi_tables=False)
    say(f"tables made ({time.monotonic() - t0w:.0f} s); writing {nint} integrations "
        f"x {nspw} windows x {nbl} baselines")

    # -- subtables ----------------------------------------------------------
    with table(f"{path}/ANTENNA", readonly=False, ack=False) as t:
        t.putcol("NAME", names)
        t.putcol("STATION", [f"NGVLA:{n}" for n in names])
        t.putcol("POSITION", enu_to_itrf(enu))
        t.putcol("DISH_DIAMETER", np.full(nant, 18.0))
    freq = np.array([FREQ0 + SPW_BANDWIDTH * s + (np.arange(nchan) + 0.5) * SPW_BANDWIDTH / nchan
                     for s in range(nspw)])
    width = SPW_BANDWIDTH / nchan
    with table(f"{path}/SPECTRAL_WINDOW", readonly=False, ack=False) as t:
        t.putcol("CHAN_FREQ", freq)
        t.putcol("CHAN_WIDTH", np.full((nspw, nchan), width))
        t.putcol("EFFECTIVE_BW", np.full((nspw, nchan), width))
        t.putcol("RESOLUTION", np.full((nspw, nchan), width))
        t.putcol("REF_FREQUENCY", freq[:, 0])
        t.putcol("TOTAL_BANDWIDTH", np.full(nspw, SPW_BANDWIDTH))
        t.putcol("NAME", [f"BB{s + 1}" for s in range(nspw)])
    corr = {2: ([9, 12], [[0, 0], [1, 1]]),
            4: ([9, 10, 11, 12], [[0, 0], [0, 1], [1, 0], [1, 1]])}
    if npol not in corr:
        raise SystemExit("--npol must be 2 (XX YY) or 4 (XX XY YX YY)")
    with table(f"{path}/POLARIZATION", readonly=False, ack=False) as t:
        n = t.nrows()
        t.putcol("NUM_CORR", np.full(n, npol, dtype=np.int32))
        t.putcol("CORR_TYPE", np.tile(np.array(corr[npol][0], dtype=np.int32), (n, 1)))
        t.putcol("CORR_PRODUCT", np.tile(np.array(corr[npol][1], dtype=np.int32), (n, 1, 1)))
    fields = [TARGET, CALIB]
    with table(f"{path}/FIELD", readonly=False, ack=False) as t:
        t.putcol("NAME", [f[0] for f in fields])
        npoly = t.getcol("PHASE_DIR").shape[1]
        dirs = np.array([[[f[1], f[2]]] * npoly for f in fields])
        for col in ("PHASE_DIR", "DELAY_DIR", "REFERENCE_DIR"):
            t.putcol(col, dirs)
    with table(f"{path}/STATE", readonly=False, ack=False) as t:
        t.putcol("OBS_MODE", ["OBSERVE_TARGET#ON_SOURCE", "CALIBRATE_PHASE#ON_SOURCE"])
    with table(f"{path}/OBSERVATION", readonly=False, ack=False) as t:
        t.putcol("TELESCOPE_NAME", ["ngVLA"] * t.nrows())

    # -- what the data are made of ------------------------------------------
    equ = enu_to_equatorial(enu)                                   # (nant, 3)
    bxyz = equ[a2] - equ[a1]                                       # (nbl, 3)
    dist = np.hypot(enu[:, 0], enu[:, 1])
    g_amp = 1.0 + rng.normal(0, 0.05, nant)
    drift_amp = 0.2 + 1.5 * np.clip(np.log10(1 + dist / 1000.0) / 3.0, 0, 1)   # rad
    drift_per = rng.uniform(300, 1800, nant)                       # s
    drift_ph0 = rng.uniform(0, 2 * np.pi, nant)
    x = np.linspace(-1, 1, nchan)
    bandpass = np.array([(1 - 0.6 * np.abs(x) ** 8) * (1 + 0.03 * np.sin(6 * x + s))
                         for s in range(nspw)])                    # (nspw, nchan)
    leak = 0.02 * np.exp(1j * rng.uniform(0, 2 * np.pi, nant))
    # A noise bank, reused at random offsets: drawing fresh noise for every
    # sample of a large MS takes longer than everything else together.
    bank_rows = max(nbl, 4096)
    bank = ((rng.normal(0, 0.08, (bank_rows, nchan, npol))
             + 1j * rng.normal(0, 0.08, (bank_rows, nchan, npol))).astype(np.complex64))
    target_scans = sorted({s for _t, s, f in sched if f == 0})
    bad_ant_scan = target_scans[len(target_scans) // 2] if target_scans else -1
    jump_scan = target_scans[-1] if target_scans else -1
    flag_ant = nant // 3                                            # flagged in one target scan
    jump_ant = (2 * nant) // 3                                      # a phase jump in another
    rfi_chan = nchan // 3
    epoch = 5.0e9                                                   # MJD s, about 2017; any will do
    ha0 = -0.75                                                     # rad: start before transit

    # -- the main table, a piece at a time ----------------------------------
    per_int = nbl * nspw
    per_chunk = max(1, int(TARGET_CHUNK // (per_int * nchan * npol * 8)))
    nrows = nint * per_int
    tab = table(path, readonly=False, ack=False)
    have = tab.nrows()
    if have < nrows:
        tab.addrows(nrows - have)
    t_start = time.monotonic()
    for k0 in range(0, nint, per_chunk):
        ks = list(range(k0, min(nint, k0 + per_chunk)))
        ni = len(ks)
        n = ni * per_int
        toff = np.array([sched[k][0] for k in ks])
        scan = np.array([sched[k][1] for k in ks])
        fld = np.array([sched[k][2] for k in ks])
        # rows: integration, then window, then baseline
        ii = np.repeat(np.arange(ni), per_int)
        ss = np.tile(np.repeat(np.arange(nspw), nbl), ni)
        bb = np.tile(np.arange(nbl), ni * nspw)
        A1, A2 = a1[bb], a2[bb]
        tt = epoch + toff[ii]
        dec = np.where(fld[ii] == 0, TARGET[2], CALIB[2])
        ha = ha0 + SIDEREAL * toff[ii] + np.where(fld[ii] == 0, 0.0, -0.002)
        X, Y, Z = bxyz[bb, 0], bxyz[bb, 1], bxyz[bb, 2]
        sh, ch, sd, cd = np.sin(ha), np.cos(ha), np.sin(dec), np.cos(dec)
        u = sh * X + ch * Y
        v = -sd * ch * X + sd * sh * Y + cd * Z
        w = cd * ch * X - cd * sh * Y + sd * Z
        uvw = np.stack([u, v, w], axis=1)

        f = freq[ss]                                               # (n, nchan)
        q = np.hypot(u, v)[:, None] * f / C                        # uv distance in wavelengths
        theta = 2.0e-9                                             # rad, ~0.4 mas
        resolved = 0.6 * np.exp(-(math.pi * theta * q) ** 2 / (4 * math.log(2)))
        model = np.where((fld[ii] == 0)[:, None], 0.4 + resolved, 2.0)   # Jy
        ph = (drift_amp[A2] * np.sin(2 * np.pi * toff[ii] / drift_per[A2] + drift_ph0[A2])
              - drift_amp[A1] * np.sin(2 * np.pi * toff[ii] / drift_per[A1] + drift_ph0[A1]))
        ph = ph + np.where((scan[ii] == jump_scan) & ((A1 == jump_ant) | (A2 == jump_ant)),
                           np.where(A2 == jump_ant, 1.5, -1.5), 0.0)
        delay = 2e-10 * ((A2 % 7) - (A1 % 7))                      # s: a phase slope in frequency
        vis = ((model * bandpass[ss]) * (g_amp[A1] * g_amp[A2])[:, None]
               * np.exp(1j * (ph[:, None] + 2 * np.pi * delay[:, None] * (f - FREQ0))))
        data = np.empty((n, nchan, npol), dtype=np.complex64)
        data[:, :, 0] = vis
        data[:, :, -1] = vis * 0.98
        if npol == 4:
            cross = (leak[A1] + np.conj(leak[A2]))[:, None] * vis
            data[:, :, 1] = cross
            data[:, :, 2] = np.conj(cross)
        start = int(rng.integers(0, bank_rows))
        idx = (start + np.arange(n)) % bank_rows
        data += bank[idx]
        # narrow-band RFI in window 0, every 7th integration, unflagged
        rfi = (ss == 0) & ((toff[ii].astype(int) % 7) == 3)
        data[rfi, rfi_chan, :] += 8.0

        flag = np.zeros((n, nchan, npol), dtype=bool)
        if nchan >= 8:
            flag[:, :1, :] = True
            flag[:, -1:, :] = True
        flag[(scan[ii] == bad_ant_scan) & ((A1 == flag_ant) | (A2 == flag_ant))] = True

        r0 = k0 * per_int
        put = lambda col, val: tab.putcol(col, val, startrow=r0, nrow=n)
        put("TIME", tt)
        put("TIME_CENTROID", tt)
        put("INTERVAL", np.full(n, INTERVAL))
        put("EXPOSURE", np.full(n, INTERVAL))
        put("ANTENNA1", A1.astype(np.int32))
        put("ANTENNA2", A2.astype(np.int32))
        put("FEED1", np.zeros(n, np.int32))
        put("FEED2", np.zeros(n, np.int32))
        put("DATA_DESC_ID", ss.astype(np.int32))
        put("FIELD_ID", fld[ii].astype(np.int32))
        put("STATE_ID", fld[ii].astype(np.int32))
        put("SCAN_NUMBER", scan[ii].astype(np.int32))
        put("PROCESSOR_ID", np.zeros(n, np.int32))
        put("OBSERVATION_ID", np.zeros(n, np.int32))
        put("ARRAY_ID", np.zeros(n, np.int32))
        put("UVW", uvw)
        put("SIGMA", np.full((n, npol), 0.08 * math.sqrt(2), np.float32))
        put("WEIGHT", np.full((n, npol), 1 / (2 * 0.08 ** 2), np.float32))
        put("DATA", data)
        put("FLAG", flag)
        put("FLAG_ROW", flag.all(axis=(1, 2)))
        done = ks[-1] + 1
        el = time.monotonic() - t_start
        say(f"  {done}/{nint} integrations  ({el:.0f} s, about "
            f"{el / done * (nint - done):.0f} s to go)")
    tab.close()
    say(f"wrote {path} in {time.monotonic() - t0w:.0f} s")
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("\n\n", 1)[1])
    ap.add_argument("out", nargs="?", help="the MS to write")
    ap.add_argument("--size", choices=list(SIZES), default="small")
    ap.add_argument("--nant", type=int, help="antennas (<= 214; fewer: core first)")
    ap.add_argument("--nspw", type=int, help="spectral windows")
    ap.add_argument("--nchan", type=int, help="channels per window")
    ap.add_argument("--npol", type=int, choices=(2, 4), help="correlations")
    ap.add_argument("--ntimes", type=int, help="1 s integrations")
    ap.add_argument("--seed", type=int, default=20261213)
    ap.add_argument("--force", action="store_true",
                    help="write even if the disk looks short, or OUT exists (replaced)")
    ap.add_argument("--list", action="store_true", help="show the sizes and stop")
    args = ap.parse_args(argv)

    if args.list:
        print(f"{'size':8} {'ant':>4} {'spw':>4} {'chan':>5} {'pol':>4} {'times':>6} "
              f"{'baselines':>10} {'rows':>8} {'samples':>8} {'disk':>8}")
        for name, dims in SIZES.items():
            e = estimate(*dims)
            print(f"{name:8} {dims[0]:4} {dims[1]:4} {dims[2]:5} {dims[3]:4} {dims[4]:6} "
                  f"{e['baselines']:10} {_fmt(e['rows']):>8} {_fmt(e['samples']):>8} "
                  f"{_fmt(e['disk'])}B")
        print("(samples: rows x channels x correlations -- what a scatter of everything "
              "draws; TW Hya's largest frame is ~31M)")
        return 0
    if not args.out:
        ap.error("give the MS to write (or --list)")

    nant, nspw, nchan, npol, ntimes = SIZES[args.size]
    nant = min(214, args.nant or nant)
    nspw, nchan = args.nspw or nspw, args.nchan or nchan
    npol, ntimes = args.npol or npol, args.ntimes or ntimes
    e = estimate(nant, nspw, nchan, npol, ntimes)
    out = Path(args.out).expanduser().resolve()
    print(f"{out}: {nant} antennas ({e['baselines']} baselines), {nspw} x {nchan} channels, "
          f"{npol} correlations, {ntimes} x {INTERVAL:g} s")
    print(f"  {_fmt(e['rows'])} rows, {_fmt(e['samples'])} samples, about "
          f"{_fmt(e['disk'])}B on disk")
    if out.exists():
        if not args.force:
            print(f"{out} exists (--force replaces it)")
            return 1
        shutil.rmtree(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(out.parent).free
    if free < 1.1 * e["disk"] and not args.force:
        print(f"only {_fmt(free)}B free on that disk (--force writes anyway)")
        return 1
    make(str(out), nant, nspw, nchan, npol, ntimes, seed=args.seed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
