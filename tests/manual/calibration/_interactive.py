"""Shared parts of the interactive checks of calibration on the fly.

Each dataset has a script (``interactive.py`` for the simulated set,
``interactive_3c391.py``, ``interactive_twhya.py``, ...).  A script holds
what is particular to its data -- how ``--prepare`` makes the tables and
the reference, and the steps to look at -- and leaves to this module:

* :class:`Step` and :func:`main`: the command line every script shares
  (``--prepare``, the walk through the steps, ``--stage``, ``--from``,
  ``--check``, ``--compare``, ``--markdown``);
* :func:`walk`: the steps one at a time, results to
  ``<folder>/checks/<stamp>.md``;
* :func:`stamp_ms` / :func:`check`: whether an MS changed since
  ``--prepare``, and its flags by baseline;
* :func:`snapshot_reference` and :func:`compare`: visplot's calibrated
  column against ``applycal``'s result on the same MS (see there).

Run a script with the Python visplot runs in (casatasks, casatools,
xarray-ms and this checkout on PYTHONPATH).
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import shutil
import sys
import textwrap
import time
from pathlib import Path
from typing import Callable, Optional

import warnings

import numpy as np

# xarray-ms's notes on padded baselines, imputed SOURCE rows and UVW frames
# are about reading, not the comparison
warnings.filterwarnings("ignore", module=r"xarray_ms(\..*)?")


@dataclasses.dataclass
class Step:
    stage: str
    title: str
    do: str
    expect: str


# ---------------------------------------------------------------------- #
# The MS: untouched? its flags                                              #
# ---------------------------------------------------------------------- #

def _stamp(path: Path) -> dict:
    out = {}
    for root, _dirs, files in os.walk(path):
        for f in files:
            p = Path(root) / f
            st = p.stat()
            out[str(p.relative_to(path))] = [st.st_size, st.st_mtime_ns]
    return out


def stamp_ms(d: Path, ms: str, name: str = "ms-stamp.json") -> None:
    """Remember the files of *ms* (size, mtime) for :func:`check`."""
    (d / "checks").mkdir(parents=True, exist_ok=True)
    (d / "checks" / name).write_text(json.dumps(_stamp(Path(ms))))


def check(d: Path, ms: str, name: str = "ms-stamp.json") -> int:
    """Whether *ms* was written since :func:`stamp_ms`, and its flags by
    baseline."""
    saved = d / "checks" / name
    if saved.is_file():
        before = json.loads(saved.read_text())
        now = _stamp(Path(ms))
        changed = sorted(k for k in set(before) | set(now) if before.get(k) != now.get(k))
        print(f"{os.path.basename(ms)} is as prepared." if not changed else
              f"{os.path.basename(ms)} changed since --prepare ({len(changed)} file(s)): "
              + ", ".join(changed[:8]) + (" ..." if len(changed) > 8 else ""))
    try:
        from cubevis.xarray import _arcae_util as au
        names = [str(x) for x in au.open_subtable(ms, "ANTENNA").getcol("NAME")]
        t = au.open_table(ms)
        try:
            a1 = np.asarray(t.getcol("ANTENNA1"))
            a2 = np.asarray(t.getcol("ANTENNA2"))
            n = np.zeros(t.nrow(), dtype=np.int64)
            step = 200_000
            for i in range(0, t.nrow(), step):
                rows = np.arange(i, min(t.nrow(), i + step), dtype=np.int64)
                f = au.as_bool(au.getcol_rows(t, "FLAG", rows))
                n[rows] = f.reshape(len(rows), -1).sum(axis=1)
        finally:
            t.close()
    except Exception as exc:                                   # noqa: BLE001
        print(f"(cannot read the flags of {ms} here: {exc})")
        return 0
    per: dict = {}
    for i in np.nonzero(n)[0]:
        key = f"{names[a1[i]]}&{names[a2[i]]}"
        per[key] = per.get(key, 0) + int(n[i])
    if not per:
        print("No flags in the MS.")
    else:
        print(f"Flagged samples in the MS: {int(n.sum()):,}")
        for k in sorted(per):
            print(f"  {k:14s} {per[k]:,}")
    return 0


# ---------------------------------------------------------------------- #
# visplot's calibrated column against applycal                              #
# ---------------------------------------------------------------------- #
#
# applycal writes CORRECTED_DATA and, with applymode='calflag', flags the
# data whose solutions are flagged -- in the MS's FLAG.  visplot must start
# from the MS's own flags (it keeps the solutions' flags apart), so a
# script runs applycal like this:
#
#     flagmanager(vis=ms, mode="save", versionname=BEFORE)
#     applycal(vis=ms, ..., flagbackup=False)
#     flagmanager(vis=ms, mode="save", versionname=APPLIED)
#     ... (split, if the guide does)
#     flagmanager(vis=ms, mode="restore", versionname=BEFORE)
#
# and later :func:`snapshot_reference` restores APPLIED, reads the
# reference rasters (values and flags) into a file, and restores BEFORE.

BEFORE = "cubevis_before_applycal"
APPLIED = "cubevis_after_applycal"


@dataclasses.dataclass
class Case:
    """One comparison: a selection of the MS and what to look at."""
    name: str
    field_names: Optional[list] = None
    pols: tuple = ("RR", "LL")
    baseline: Optional[tuple] = None        # for the per-sample Channel x Time view
    spw: Optional[list] = None


def _reader(ms: str, column: str = "DATA"):
    from cubevis.toolbox.visplot.data.msv2_backend import MSv2Backend
    from cubevis.toolbox.visplot.local_visibility_reader import LocalVisibilityReader
    b = MSv2Backend(ms, data_column=column)
    b.open()
    return LocalVisibilityReader(b)


def _views(case: Case):
    yield ("BASELINE", "TIME", {})
    if case.baseline:
        yield ("CHANNEL", "TIME", {"baselines": [tuple(case.baseline)]})


def _raster(reader, case: Case, y, x, q, pol, extra, column):
    from cubevis.toolbox.visplot.axes import Axis
    from cubevis.toolbox.visplot.selection import SelectionSpec
    sel = SelectionSpec(data_column=column, field_names=case.field_names, spw=case.spw,
                        **extra)
    agg = reader.query_raster(Axis[y], Axis[x], Axis[q], sel, polarization=pol,
                              max_cells=20_000_000)[0]
    return np.asarray(agg.values, dtype=float)


def _keys(case):
    for y, x, extra in _views(case):
        for q in ("AMPLITUDE", "PHASE"):
            for pol in case.pols:
                yield f"{case.name}|{y}x{x}|{q}|{pol}", (y, x, q, pol, extra)


def snapshot_reference(ms: str, cases: list, out: str, *, applied: str = APPLIED,
                       before: str = BEFORE) -> str:
    """Read applycal's result (CORRECTED_DATA, with the flags applycal left:
    flag version *applied*) for every case into *out* (``.npz``), then
    put the MS's flags back (*before*)."""
    from casatasks import flagmanager
    flagmanager(vis=ms, mode="restore", versionname=applied, merge="replace")
    try:
        ref = _reader(ms, "CORRECTED_DATA")
        arrays = {}
        try:
            for case in cases:
                for key, (y, x, q, pol, extra) in _keys(case):
                    arrays[key] = _raster(ref, case, y, x, q, pol, extra, "CORRECTED")
        finally:
            ref.close()
    finally:
        flagmanager(vis=ms, mode="restore", versionname=before, merge="replace")
    np.savez_compressed(out, **{k.replace("|", "__"): v for k, v in arrays.items()})
    return out


def compare(ms: str, spec, cases: list, reference: str, *, workdir: str,
            limit_gb: float = 4.0, report: Optional[Path] = None) -> bool:
    """visplot's calibrated column of *ms* (*spec*: the Cal Library)
    against the reference *snapshot_reference* wrote: the same flags (NaN
    where flagged), values within float32 rounding.  Prints a table (and
    writes it to *report*); True when every row agrees."""
    from cubevis.toolbox.visplot import onthefly_reader as O
    ref = np.load(reference)
    otf = O.OnTheFlyReader(_reader(ms), ms, spec, workdir=workdir, limit_gb=limit_gb)
    rows = []
    ok_all = True
    try:
        for case in cases:
            for key, (y, x, q, pol, extra) in _keys(case):
                k = key.replace("|", "__")
                if k not in ref:
                    rows.append((case.name, f"{y} x {x}", q, pol, "no reference", "", ""))
                    ok_all = False
                    continue
                r = ref[k]
                try:
                    a = _raster(otf, case, y, x, q, pol, extra, O.ON_THE_FLY)
                except Exception as exc:                       # noqa: BLE001
                    rows.append((case.name, f"{y} x {x}", q, pol, f"error: {exc}", "", ""))
                    ok_all = False
                    continue
                if a.shape != r.shape:
                    rows.append((case.name, f"{y} x {x}", q, pol,
                                 f"shape {a.shape} vs {r.shape}", "", ""))
                    ok_all = False
                    continue
                same_flags = np.array_equal(np.isnan(a), np.isnan(r))
                both = ~np.isnan(a) & ~np.isnan(r)
                diff = np.abs(a[both] - r[both])
                if q == "PHASE":
                    diff = np.minimum(diff, 360.0 - diff)
                    good = diff.size == 0 or float(diff.max()) < 1e-2
                else:
                    scale = np.maximum(np.abs(r[both]), 1e-12)
                    good = diff.size == 0 or float((diff / scale).max()) < 1e-4
                ok = same_flags and good
                ok_all &= ok
                rows.append((case.name, f"{y} x {x}", q, pol, "ok" if ok else "DIFFERS",
                             f"{int(np.isnan(r).sum()):,} / {r.size:,}"
                             + ("" if same_flags else
                                f" (visplot {int(np.isnan(a).sum()):,})"),
                             f"{float(diff.max()) if diff.size else 0:.3g}"))
        sol = sum(getattr(sc, "solution_flagged", 0) for sc in getattr(otf, "_scratch", ()))
    finally:
        otf.close()
    lines = ["| Case | View | Quantity | Corr | Result | Flagged cells (applycal) | Max diff |",
             "|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    lines += ["", f"Samples flagged by their solutions in the calibrated copies: {sol:,}",
              "", "All agree." if ok_all else "SOME DIFFER."]
    text = "\n".join(lines)
    print(text)
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(text + "\n")
    return ok_all


def applycal_keeping_flags(ms: str, calls: list) -> None:
    """Run the guide's ``applycal`` calls (each a dict of arguments) on
    *ms*, saving the flags before (:data:`BEFORE`) and after
    (:data:`APPLIED`) and leaving the MS with the *after* flags (for a
    split that follows); :func:`restore_before` puts the MS's own back."""
    from casatasks import applycal, flagmanager
    _drop_version(ms, BEFORE)
    _drop_version(ms, APPLIED)
    flagmanager(vis=ms, mode="save", versionname=BEFORE)
    for kw in calls:
        applycal(vis=ms, flagbackup=False, **kw)
    flagmanager(vis=ms, mode="save", versionname=APPLIED)


def restore_before(ms: str) -> None:
    from casatasks import flagmanager
    flagmanager(vis=ms, mode="restore", versionname=BEFORE, merge="replace")


def _drop_version(ms: str, name: str) -> None:
    from casatasks import flagmanager
    try:
        versions = flagmanager(vis=ms, mode="list") or {}
        names = [v.get("name") for v in versions.values() if isinstance(v, dict)]
    except Exception:                                          # noqa: BLE001
        names = []
    if name in names:
        flagmanager(vis=ms, mode="delete", versionname=name)


def copy_ms(src: str, dst: Path) -> str:
    """A copy of *src* at *dst* (replacing it), with its .flagversions."""
    src = os.path.abspath(os.path.expanduser(src))
    if os.path.abspath(str(dst)) == src:
        return src
    for p in (dst, Path(str(dst) + ".flagversions")):
        if p.exists():
            shutil.rmtree(p)
    shutil.copytree(src, dst)
    if os.path.isdir(src + ".flagversions"):
        shutil.copytree(src + ".flagversions", str(dst) + ".flagversions")
    return str(dst)


def write_callib(path: Path, entries: list) -> str:
    """A Cal Library file from :class:`cubevis.calibration.ApplyEntry`
    keywords (one dict an entry); returns its text."""
    from cubevis.calibration import ApplyEntry, ApplySpec
    spec = ApplySpec(tuple(ApplyEntry(**e) for e in entries), base=str(path.parent))
    text = spec.to_text(absolute=True)
    path.write_text(text + ("\n" if not text.endswith("\n") else ""))
    return text


def run(label: str, fn: Callable, *a, **kw):
    """One preparation step, timed and told."""
    t0 = time.perf_counter()
    print(f"-- {label} ...", flush=True)
    out = fn(*a, **kw)
    print(f"   {label}: {time.perf_counter() - t0:.0f} s", flush=True)
    return out


# ---------------------------------------------------------------------- #
# Walking the steps                                                         #
# ---------------------------------------------------------------------- #

def markdown(title: str, steps: list, p: dict) -> str:
    out = [f"# {title}", ""]
    stage = None
    for i, s in enumerate(steps, 1):
        if s.stage != stage:
            stage = s.stage
            out += [f"## {stage}", ""]
        out += [f"**{i}. {s.title}**", "", "Do:", "", "```", s.do.format(**p), "```", "",
                f"Expect: {s.expect.format(**p)}", ""]
    return "\n".join(out)


def walk(d: Path, steps: list, p: dict, stage: Optional[str], start: int,
         title: str) -> int:
    todo = [(i, s) for i, s in enumerate(steps, 1)
            if i >= start and (stage is None or s.stage.lower() == stage.lower())]
    out_dir = d / "checks"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / (time.strftime("%Y%m%d-%H%M%S") + ".md")
    results: dict = {}
    notes: dict = {}

    def save():
        lines = [f"# {title}, {time.strftime('%Y-%m-%d %H:%M')}", "",
                 f"Folder: {d}", "", "| # | Stage | Step | Result | Note |",
                 "|---|---|---|---|---|"]
        for i, s in todo:
            lines.append(f"| {i} | {s.stage} | {s.title} | {results.get(i, '')} | "
                         f"{' / '.join(notes.get(i, [])).replace('|', '/')} |")
        tally = {k: sum(1 for v in results.values() if v == k)
                 for k in ("passed", "failed", "skipped")}
        lines += ["", ", ".join(f"{v} {k}" for k, v in tally.items())]
        out.write_text("\n".join(lines) + "\n")

    k = 0
    width = min(shutil.get_terminal_size((100, 20)).columns, 100)
    while 0 <= k < len(todo):
        i, s = todo[k]
        print("\n" + "=" * width)
        print(f"{i}/{len(steps)}  [{s.stage}]  {s.title}")
        print("-" * width + "\nDo:\n" + textwrap.indent(s.do.format(**p), "    "))
        print("Expect:\n" + textwrap.indent(textwrap.fill(s.expect.format(**p), width - 4),
                                            "    "))
        ans = input("[p]assed [f]ailed [s]kip [n]ote [b]ack [q]uit > ").strip().lower()
        if ans.startswith("q"):
            break
        if ans.startswith("b"):
            k = max(0, k - 1)
            continue
        if ans.startswith("n"):
            notes.setdefault(i, []).append(input("note > ").strip())
            save()
            continue
        if ans.startswith("p"):
            results[i] = "passed"
        elif ans.startswith("f"):
            results[i] = "failed"
            notes.setdefault(i, []).append(input("what did you see? > ").strip())
        elif ans.startswith("s"):
            results[i] = "skipped"
        else:
            continue
        save()
        k += 1
    save()
    failed = [i for i, r in results.items() if r == "failed"]
    print(f"\nResults: {out}" + (f"  (failed: {', '.join(map(str, failed))})" if failed else ""))
    return 1 if failed else 0


def main(argv, *, title: str, steps: list, paths: Callable[[Path], dict],
         prepare: Callable, ms_key: str = "MS", compare_fn: Optional[Callable] = None,
         prepare_args: Callable = lambda ap: None, doc: str = "") -> int:
    """The command line a dataset's script shares.  *paths(folder)* gives
    the names its steps use; *prepare(folder, args)* makes the folder;
    *compare_fn(folder, args)* runs the numeric comparison again."""
    ap = argparse.ArgumentParser(description=doc.split("\n\n")[0] if doc else title,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?", help="the prepared folder")
    ap.add_argument("--prepare", metavar="FOLDER", help="make FOLDER ready (see the script)")
    ap.add_argument("--check", action="store_true", help="the MS untouched? its flags")
    ap.add_argument("--compare", action="store_true",
                    help="visplot's calibrated column against applycal again")
    ap.add_argument("--stage", help="only this stage's steps")
    ap.add_argument("--from", dest="start", type=int, default=1, help="start at this step")
    ap.add_argument("--markdown", action="store_true", help="print the steps as Markdown")
    prepare_args(ap)
    a = ap.parse_args(argv)
    if a.prepare:
        return prepare(Path(os.path.expanduser(a.prepare)).resolve(), a)
    if a.markdown:
        p = (paths(Path(a.folder).resolve()) if a.folder
             else {k: f"<{k}>" for k in paths(Path("FOLDER"))})
        print(markdown(title, steps, p))
        return 0
    if not a.folder:
        ap.error("name the prepared folder (or --prepare FOLDER, or --markdown)")
    d = Path(os.path.expanduser(a.folder)).resolve()
    p = paths(d)
    if not Path(p[ms_key]).is_dir():
        print(f"{d} is not prepared:  {Path(sys.argv[0]).name} --prepare {d} ...")
        return 1
    if a.check:
        return check(d, p[ms_key])
    if a.compare:
        if compare_fn is None:
            print("This dataset has no numeric comparison.")
            return 0
        return 0 if compare_fn(d, a) else 1
    return walk(d, steps, p, a.stage, a.start, title)


_STOKES = {1: "I", 2: "Q", 3: "U", 4: "V", 5: "RR", 6: "RL", 7: "LR", 8: "LL",
           9: "XX", 10: "XY", 11: "YX", 12: "YY"}


def corr_names(ms: str) -> list:
    """The correlations of the MS's first polarization setup."""
    from casatools import table
    tb = table()
    tb.open(ms + "/POLARIZATION")
    try:
        return [_STOKES.get(int(c), str(c)) for c in tb.getcell("CORR_TYPE", 0)]
    finally:
        tb.close()


def antenna_names(ms: str) -> list:
    from casatools import table
    tb = table()
    tb.open(ms + "/ANTENNA")
    try:
        return [str(n) for n in tb.getcol("NAME")]
    finally:
        tb.close()


def field_names(ms: str) -> list:
    from casatools import table
    tb = table()
    tb.open(ms + "/FIELD")
    try:
        return [str(n) for n in tb.getcol("NAME")]
    finally:
        tb.close()


def best_baseline(ms: str, field_id: int, antenna: Optional[str] = None) -> Optional[list]:
    """The baseline (names) with the most unflagged rows on *field_id*,
    among those with *antenna* when given: a per-sample view worth
    comparing (not one flagged throughout)."""
    from casatools import table
    names = antenna_names(ms)
    tb = table()
    tb.open(ms)
    try:
        sub = tb.query(f"FIELD_ID=={int(field_id)} && !all(FLAG)",
                       columns="ANTENNA1,ANTENNA2")
        try:
            a1 = np.asarray(sub.getcol("ANTENNA1")) if sub.nrows() else np.zeros(0, int)
            a2 = np.asarray(sub.getcol("ANTENNA2")) if sub.nrows() else np.zeros(0, int)
        finally:
            sub.close()
    finally:
        tb.close()
    keep = a1 != a2
    if antenna in names:
        i = names.index(antenna)
        keep &= (a1 == i) | (a2 == i)
    if not keep.any():
        return None
    pairs, counts = np.unique(np.stack([a1[keep], a2[keep]], axis=1), axis=0,
                              return_counts=True)
    a, b = pairs[int(np.argmax(counts))]
    return [names[int(a)], names[int(b)]]


def peak_memory_gb() -> float:
    """This process's peak resident memory so far (GB)."""
    import resource
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / 1e9 if sys.platform == "darwin" else r * 1024 / 1e9


def compare_in_subprocess(script: str, d: Path, args: list) -> bool:
    """Run ``script d --compare args`` in a new Python: a comparison's
    readers and caches leave with it (2026-12-30: several in one process,
    after tclean and the rest, ran out of memory on a laptop)."""
    import subprocess
    rc = subprocess.run([sys.executable, script, str(d), "--compare", *args]).returncode
    return rc == 0


def save_state(d: Path, **state) -> None:
    (d / "checks").mkdir(parents=True, exist_ok=True)
    (d / "checks" / "prepared.json").write_text(json.dumps(state, indent=1, default=str))


def load_state(d: Path) -> dict:
    p = d / "checks" / "prepared.json"
    return json.loads(p.read_text()) if p.is_file() else {}


def cases_from(state_cases: list) -> list:
    return [Case(name=c["name"], field_names=c.get("field_names"), pols=tuple(c["pols"]),
                 baseline=tuple(c["baseline"]) if c.get("baseline") else None,
                 spw=c.get("spw")) for c in state_cases]
