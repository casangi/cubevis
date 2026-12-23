#!/usr/bin/env python3
"""Run the calplot manual tests from a saved setup: one file, one process.

As visplot's runner (``tests/manual/visplot/run_suite.py``), with the same
command line, for ``tests/manual/calplot``::

    python run_suite.py --init                 # write calplot-tests.toml here; edit it
    python run_suite.py                        # run everything it names
    python run_suite.py -k caltab -k grid      # only runs whose names contain these
    python run_suite.py --failed               # again, only what failed last time
    python run_suite.py --list                 # what would run, and with what
    python run_suite.py --no-remote            # this once, no remote kernel ([run] remote)
    python run_suite.py --fetch                # get or make the tables the setup names

The setup names the tables (``CALTABLES``: a folder holding ``tl016b/``
from vlba_tl016b_caltables_v1.tar.gz and ``sim/`` from ``make_caltables.py``), the
interpreter, and the browser check.  Without the tables, the tests of real
and simulated tables skip and the rest run on synthetic tables; without
casatools in the interpreter, the comparisons with CASA's own reads skip.

``--fetch`` fills ``CALTABLES`` (section ``[fetch]`` of the setup): the
TL016B tables downloaded from casa.nrao.edu (or another archive of them,
a path or URL), or made from the TL016B data with
``tl016b_caltables.py``; the simulated set made with
``make_caltables.py``; and any items of casangi's test data named.  What
is there already is left alone.  Making tables needs an interpreter with
casatools and casatasks (``casa_python``).

Besides the test files, the setup can run ``cal_grid_browser_check.py``
(calplot C1a in Chromium) and ``calplot_browser_check.py`` (the window,
C1b) on chosen tables, as two more runs named after them; their
screenshots go beside their logs.

Each run writes ``<outdir>/<stamp>/``: a log per run, ``summary.txt``, and
``results.json``; the summary ends with what changed since the previous
run in the same outdir.

The machinery is shared with visplot's runner (``../suite_runner.py``).
Needs only the standard library (Python >= 3.11, for tomllib) and pytest.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))                 # tests/manual: suite_runner
from suite_runner import (Job, Suite, download, extract, is_url,   # noqa: E402
                          main as _main, run_logged, sha256)

TEMPLATE = '''\
# calplot manual tests: the setup run_suite.py runs them with.
# Relative paths are relative to this file.  Edit, then: python run_suite.py

[env]
# A folder holding the tables (see test_caltab.py):
#   tl016b/  the tables of vlba_tl016b_caltables_v1.tar.gz (python run_suite.py --fetch)
#   sim/     python devel/tools/calplot/make_caltables.py <folder>/sim
# Leave it out to run on synthetic tables only.
CALTABLES = "caltables"
# Anything else here is passed to the tests as is.

[run]
files = "test_*.py"          # a glob, or a list of globs
skip = []                    # globs of files never to run
outdir = "~/calplot-test-runs"
open_files = 8192            # ulimit -n for the tests
timeout = 900                # seconds per run
# The interpreter; empty: the one running this.  One with casatools (a
# casa6 build) also runs the comparisons with CASA's own reads.
python = ""
pytest_args = ["-q", "-rfE", "-p", "no:cacheprovider"]
# false: leave out the remote-kernel settings (CUBEVIS_TEST_KERNEL,
# CUBEVIS_TEST_KERNEL_MS, CUBEVIS_TEST_KERNEL_PS) for every run, keeping them
# here; the kernel tests then run as when they are left out (on a kernel
# on this computer, or skipped).  --no-remote / --remote override this for one run.
remote = true

[browser]
# cal_grid_browser_check.py: each table as a grid of antennas in Chromium;
# calplot_browser_check.py: the calplot window on each (stepping, keys, theme).
enabled = true
# Tables, relative to CALTABLES (or absolute).
tables = ["tl016b/cal1.apcal", "tl016b/tl016b.bpass", "tl016b/cal1.dcal",
          "tl016b/tl016b.gff", "tl016b/tl016b.tsys", "tl016b/tl016b.accor"]
views = [0]                  # which of each table's default views (0: the first)
chrome = ""                  # Chrome / Chromium executable or .app; empty: Google Chrome
# C1e3: also the window with each table read on this Jupyter kernel
# ("python3": a kernel on this computer, which must see the tables at the
# same paths); empty: not.  With [run] remote = false, "python3" instead.
kernel = ""

[fetch]
# python run_suite.py --fetch: fill CALTABLES.  What is there is left alone.
# An interpreter with casatools and casatasks (and CASA's measures data),
# to make tables; empty: [run] python.  pip install casatools casatasks casadata six
casa_python = ""
# tl016b/: an archive of the tables devel/tools/calplot/tl016b_caltables.py
# makes, a path or an http(s) URL (empty: the one below), with its SHA-256
# if you have it ...
tl016b_tgz = "https://casa.nrao.edu/download/devel/casavis/data/vlba_tl016b_caltables_v1.tar.gz"
tl016b_sha256 = "b44ae503a96325f996c801291db5f6b75bff8c75db1e552f91854186ae2625c6"
# ... or, used instead when given, the TL016B data to make them from, with
# casa_python: the guide's
# TL016B.idifits (3.8 GB; CASA guide "VLBA Basic Phase-referencing
# Calibration and Imaging", or the NRAO archive, project TL016), or an MS
# made from it.  A path or URL.  (A subset makes different tables than the
# tests expect.)
tl016b_source = ""
# sim/ is made with make_caltables.py when casa_python has casatools.
make_sim = true
# Items of casangi's test data (toolviper's manifest) into CALTABLES/casangi/,
# e.g. ["VLBA_TL016B_split.ms", "locit-input-pha.cal", "fft_locit_input.sbd"]
casangi = []
casangi_manifest = "https://downloadnrao.org/file.download.json"
'''

BROWSER_DEFAULTS = {"enabled": False, "tables": [], "views": [0], "chrome": "", "kernel": ""}


def _browser(cfg: dict) -> dict:
    return {**BROWSER_DEFAULTS, **(cfg["raw"].get("browser") or {})}


def _table_paths(cfg: dict, tables) -> list[str]:
    root = cfg["env"].get("CALTABLES", "")
    out = []
    for t in tables:
        t = os.path.expanduser(str(t))
        if not os.path.isabs(t):
            t = os.path.join(root, t) if root else str((cfg["path"].parent / t).resolve())
        out.append(t)
    return out


def extra_jobs(cfg: dict) -> list:
    """The browser checks over every table of the setup: the grid (one run
    per view) and the window (``calplot_browser_check.py``, C1b), and with
    ``kernel`` the window again with the tables read on it (C1e3)."""
    b = _browser(cfg)
    if not b["enabled"] or not b["tables"]:
        return []
    script = HERE / "cal_grid_browser_check.py"
    tables = _table_paths(cfg, b["tables"])
    chrome = os.path.expanduser(str(b["chrome"])) if b["chrome"] else ""
    views = list(b["views"]) or [0]
    jobs = []
    for v in views:
        name = "cal_grid_browser_check" + ("" if views == [0] else f"[view{v}]")

        def cmd(py, outdir, v=v, name=name):
            return ([py, str(script), *tables, "--view", str(v), "--out", str(outdir / name)]
                    + (["--chrome", chrome] if chrome else []))
        jobs.append(Job(name, script, dict(cfg["env"]), cmd))
    win = HERE / "calplot_browser_check.py"

    def wcmd(py, outdir):
        return ([py, str(win), *tables, "--out", str(outdir / "calplot_browser_check")]
                + (["--chrome", chrome] if chrome else []))
    jobs.append(Job("calplot_browser_check", win, dict(cfg["env"]), wcmd))
    kernel = str(b.get("kernel") or "").strip()
    if kernel and not cfg["run"]["remote"]:
        kernel = "python3"           # [run] remote = false: a kernel on this computer
    if kernel:
        # C1e3: the window with the tables read on a kernel; its Save PNG…
        # against a local plotfile=, the same pixels
        def rcmd(py, outdir):
            return ([py, str(win), *tables, "--kernel", kernel,
                     "--out", str(outdir / "calplot_browser_check_remote")]
                    + (["--chrome", chrome] if chrome else []))
        jobs.append(Job("calplot_browser_check[remote]", win, dict(cfg["env"]), rcmd))
    return jobs


def describe(cfg: dict) -> list:
    """What the setup will find: the tables, casatools, the browser."""
    lines = []
    root = cfg["env"].get("CALTABLES")
    if not root:
        lines.append("  (no CALTABLES: synthetic tables only)")
    else:
        for sub, what in (("tl016b", "the TL016B tables"), ("sim", "the simulated set")):
            d = os.path.join(root, sub)
            n = len([p for p in os.listdir(d) if not p.endswith(".ms")
                     and os.path.exists(os.path.join(d, p, "table.dat"))]) \
                if os.path.isdir(d) else 0
            lines.append(f"  {sub}/: {n} tables" if n else
                         f"  ** no {sub}/ in CALTABLES: the tests of {what} will skip")
    py = cfg["run"]["python"] or sys.executable
    try:
        has = subprocess.run([py, "-c", "import casatools"], capture_output=True,
                             timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        has = False
    if not has:
        lines.append("  (no casatools in the interpreter: the comparisons with CASA skip)")
    b = _browser(cfg)
    if b["enabled"] and b["tables"]:
        missing = [t for t in _table_paths(cfg, b["tables"]) if not os.path.exists(t)]
        if missing:
            lines.append(f"  ** browser check: {len(missing)} table(s) not found "
                         f"({os.path.basename(missing[0])} ...): it will not run")
    return lines


# --------------------------------------------------------------------------- #
# --fetch                                                                      #
# --------------------------------------------------------------------------- #

TL016B_URL = "https://casa.nrao.edu/download/devel/casavis/data/vlba_tl016b_caltables_v1.tar.gz"
TL016B_SHA256 = "b44ae503a96325f996c801291db5f6b75bff8c75db1e552f91854186ae2625c6"
FETCH_DEFAULTS = {"casa_python": "", "tl016b_tgz": "", "tl016b_sha256": "", "tl016b_source": "",
                  "make_sim": True, "casangi": [],
                  "casangi_manifest": "https://downloadnrao.org/file.download.json"}
TOOLS = HERE.parents[2] / "devel" / "tools" / "calplot"
GUIDE = "VLBA Basic Phase-referencing Calibration and Imaging"


_PROBE = ("import os, casatools, casatasks\n"
          "for m in (casatools, casatasks):\n"
          "    print(os.path.dirname(os.path.dirname(os.path.abspath(m.__file__))))\n")


def _casa_env(py: str) -> dict | None:
    """The environment to run *py* with so that a script finds casatools and
    casatasks, or None if *py* cannot import them.

    Checked from the current folder, as the tests run: ``python -c`` and
    ``python -m pytest`` see it, but a script sees its own folder instead,
    so where they were found goes on the script's PYTHONPATH (casatools in
    the current folder, a link into a casa6 build, works for the tests and
    would otherwise not for the scripts)."""
    try:
        out = subprocess.run([py, "-c", _PROBE], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode:
        return None
    dirs = list(dict.fromkeys(d for d in out.stdout.splitlines() if d))
    old = os.environ.get("PYTHONPATH")
    return {**os.environ, "PYTHONPATH": os.pathsep.join(dirs + ([old] if old else []))}


def _local(src: str, downloads: Path, digest: str = "") -> Path:
    """*src* as a local path: downloaded into *downloads* if it is a URL."""
    if is_url(src):
        return download(src, downloads, digest=digest or None)
    p = Path(os.path.expanduser(src)).resolve()
    if not p.exists():
        raise FileNotFoundError(f"no such file: {p}")
    if digest and p.is_file() and sha256(p) != digest:
        raise RuntimeError(f"{p}: its SHA-256 is not {digest}")
    return p


def _unpack_tables(archive: Path, dest: Path) -> list:
    """The tables of a ``caltables.tgz`` into *dest*: at its top level, or
    in one folder (a ``tl016b/`` packed whole)."""
    import shutil
    top = extract(archive, dest)
    if len(top) == 1 and (dest / top[0]).is_dir() and not (dest / top[0] / "table.dat").exists():
        inner = dest / top[0]
        for p in inner.iterdir():
            shutil.move(str(p), dest / p.name)
        inner.rmdir()
    return sorted(p.name for p in dest.iterdir() if (p / "table.dat").exists())


def fetch(cfg: dict) -> int:
    root = cfg["env"].get("CALTABLES")
    if not root:
        print("  set CALTABLES in [env]: the folder the tables go in")
        return 2
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    f = {**FETCH_DEFAULTS, **(cfg["raw"].get("fetch") or {})}
    downloads, logs = root / "downloads", root / "fetch-logs"
    py = os.path.expanduser(f["casa_python"] or cfg["run"]["python"] or sys.executable)
    casa_env = False                    # not yet checked

    def casa() -> bool:
        nonlocal casa_env
        if casa_env is False:
            casa_env = _casa_env(py)
            print(f"  casatools and casatasks in {py}: {'yes' if casa_env else 'no'}")
        return casa_env is not None

    ok = True

    # --- tl016b/ ---------------------------------------------------------------------------
    tl = root / "tl016b"
    print("tl016b/:")
    if (tl / "tl016b.gff" / "table.dat").exists():
        print(f"  have {tl}")
    elif f["tl016b_source"]:
        if not casa():
            print("  ** making the TL016B tables needs casatools and casatasks (casa_python)")
            ok = False
        else:
            try:
                src = _local(f["tl016b_source"], downloads)
                work = root / "work" / "tl016b"
                rc = run_logged([py, TOOLS / "tl016b_caltables.py", src, work],
                                logs / "tl016b_caltables.log", env=casa_env)
                tgz = work / "caltables.tgz"
                if rc or not tgz.exists():
                    print("  ** tl016b_caltables.py did not finish (its log, above)")
                    ok = False
                else:
                    tables = _unpack_tables(tgz, tl)
                    print(f"  made {len(tables)} tables into {tl}: {', '.join(tables)}")
                    print(f"  (the MS and its copies stay in {work}; delete it when done)")
            except Exception as exc:                                    # noqa: BLE001
                print(f"  ** could not make them: {exc}")
                ok = False
    else:
        tgz = f["tl016b_tgz"] or TL016B_URL
        try:
            digest = f["tl016b_sha256"] or (TL016B_SHA256 if tgz == TL016B_URL else "")
            tables = _unpack_tables(_local(tgz, downloads, digest), tl)
            print(f"  unpacked {len(tables)} tables into {tl}: {', '.join(tables)}")
        except Exception as exc:                                        # noqa: BLE001
            print(f"  ** could not get {tgz}: {exc}\n"
                  "     tl016b_source = TL016B.idifits (3.8 GB; CASA guide\n"
                  f"     \"{GUIDE}\", or the NRAO archive, project TL016)\n"
                  "     makes them instead, with casa_python.")
            ok = False

    # --- sim/ ------------------------------------------------------------------------------
    sim = root / "sim"
    print("sim/:")
    if (sim / "sim.G" / "table.dat").exists():
        print(f"  have {sim}")
    elif not f["make_sim"]:
        print("  not made (make_sim = false)")
    elif not casa():
        print("  ** making the simulated set needs casatools and casatasks (casa_python):\n"
              "     pip install casatools casatasks casadata six")
        ok = False
    else:
        rc = run_logged([py, TOOLS / "make_caltables.py", sim], logs / "make_caltables.log",
                        env=casa_env)
        made = (sim / "sim.G" / "table.dat").exists()
        print(f"  made {sim}" if (rc == 0 and made) else "  ** make_caltables.py failed (above)")
        ok = ok and rc == 0 and made

    # --- casangi's test data -------------------------------------------------------------------
    if f["casangi"]:
        print("casangi/:")
        dest = root / "casangi"
        try:
            manifest = _manifest(f["casangi_manifest"], downloads)
        except Exception as exc:                                        # noqa: BLE001
            print(f"  ** could not read the manifest {f['casangi_manifest']}: {exc}")
            return 1
        base = f["casangi_manifest"].rsplit("/", 1)[0]
        for name in f["casangi"]:
            if (dest / name).exists():
                print(f"  have {dest / name}")
                continue
            meta = manifest.get(name)
            if meta is None:
                print(f"  ** {name} is not in the manifest")
                ok = False
                continue
            path = meta.get("path", "").strip("/")
            url = f"{base}/{path}/{meta['file']}" if path else f"{base}/{meta['file']}"
            try:
                zf = download(url, downloads)
                if meta.get("hash") and sha256(zf) != meta["hash"]:
                    print(f"  note: {zf.name}'s SHA-256 differs from the manifest's hash")
                top = extract(zf, dest)
                print(f"  {name}: {', '.join(top)}")
            except Exception as exc:                                    # noqa: BLE001
                print(f"  ** {name}: {exc}")
                ok = False
    return 0 if ok else 1


def _manifest(url: str, downloads: Path) -> dict:
    import json
    import urllib.request
    if is_url(url):
        with urllib.request.urlopen(url) as r:
            data = json.loads(r.read().decode())
    else:
        data = json.loads(Path(os.path.expanduser(url)).read_text())
    return data.get("metadata", data)


SUITE = Suite(name="calplot", here=HERE, template=TEMPLATE, run_defaults={"timeout": 900},
              check_paths=("CALTABLES",), extra_jobs=extra_jobs, describe=describe,
              fetch=fetch)


def main(argv=None) -> int:
    return _main(SUITE, argv, description=__doc__.split("\n\n")[0])


if __name__ == "__main__":
    sys.exit(main())
