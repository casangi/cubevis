#!/usr/bin/env python3
"""Run the visplot manual tests from a saved setup: one file, one process.

The setup (data sets, remote kernel, cache size, ...) lives in a TOML file,
not in shell history (Darrell, 2026-12-11)::

    python run_suite.py --init                 # write visplot-tests.toml here; edit it
    python run_suite.py                        # run everything it names
    python run_suite.py -k drawers -k prefs    # only files whose names contain these
    python run_suite.py --failed               # again, only what failed last time
    python run_suite.py --list                 # what would run, and with what

Why one process per file: run as one pytest process, the whole suite with
the TW Hya data grows past what a laptop has.  The frame cache is
process-wide (``CUBEVIS_VISPLOT_FRAME_CACHE_MB``), a read briefly takes
about four times a frame, and every plotter a test made stays in memory until
the process ends.  Here each file starts from nothing and gives it all back
when it ends.  A file that runs every test once per backend
(``_backend_matrix``, with both MS and PS set) gets one process per backend,
as ``devel/tools/visplot_headless/runtests.sh`` (whose replacement this is)
did.

Each run writes ``<outdir>/<stamp>/``: a log per file, ``summary.txt``, and
``results.json``.  The summary ends with what changed since the previous run
in the same outdir (newly failing, newly passing), so a run after a change is
compared with the one before it without keeping notes.

Needs only the standard library (Python >= 3.11, for tomllib) and pytest.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import resource
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]                       # tests/manual/visplot -> repo root
CONFIG_NAMES = ("visplot-tests.toml",)
USER_CONFIG = Path.home() / ".config" / "cubevis" / "visplot-tests.toml"

TEMPLATE = '''\
# visplot manual tests: the setup run_suite.py runs them with.
# Relative paths are relative to this file.  Edit, then: python run_suite.py

[env]
# The data the tests read (see README.md in this directory).
MS = "sis14_twhya_calibrated_flagged.ms"
PS = "sis14_twhya_calibrated_flagged.ps.zarr"
# The remote-kernel tests; leave these out to skip them.
# CUBEVIS_TEST_KERNEL = "zuul06-visplot-devel"
# CUBEVIS_TEST_KERNEL_MS = "/home/zuul06-2/dschieb/casa/visplot/sis14_twhya_calibrated_flagged.ms"
# CUBEVIS_TEST_KERNEL_PS = "/home/zuul06-2/dschieb/casa/visplot/sis14_twhya_calibrated_flagged.ps.zarr"
# The frame cache, per test process (MiB).  Smaller keeps a laptop
# responsive; the cache's own tests set their own sizes.
CUBEVIS_VISPLOT_FRAME_CACHE_MB = "4096"
# Anything else here is passed to the tests as is, e.g.
# CUBEVIS_TEST_FIELD = "3c279"

[run]
files = "test_*.py"          # a glob, or a list of globs
skip = []                    # globs of files never to run
outdir = "~/visplot-test-runs"
open_files = 8192            # ulimit -n for the tests
timeout = 1800               # seconds per file (per backend pass)
python = ""                  # the interpreter; empty: the one running this
pytest_args = ["-q", "-rfE", "-p", "no:cacheprovider"]
split_backends = true        # one process per backend for _backend_matrix files
'''


# --------------------------------------------------------------------------- #
# Configuration                                                                #
# --------------------------------------------------------------------------- #

def find_config(given: str | None) -> Path | None:
    if given:
        return Path(given).expanduser().resolve()
    for d in (Path.cwd(), HERE):
        for n in CONFIG_NAMES:
            if (d / n).is_file():
                return (d / n).resolve()
    return USER_CONFIG if USER_CONFIG.is_file() else None


def load_config(path: Path) -> dict:
    import tomllib
    with open(path, "rb") as fh:
        cfg = tomllib.load(fh)
    run = {"files": "test_*.py", "skip": [], "outdir": "~/visplot-test-runs",
           "open_files": 8192, "timeout": 1800, "python": "",
           "pytest_args": ["-q", "-rfE", "-p", "no:cacheprovider"],
           "split_backends": True}
    run.update(cfg.get("run", {}))
    env = {}
    for k, v in (cfg.get("env") or {}).items():
        v = str(v)
        # A relative path that names something next to the config: make it
        # absolute, since the tests do not run from there.
        if v and not os.path.isabs(v) and not v.startswith("~"):
            cand = (path.parent / v)
            if cand.exists():
                v = str(cand.resolve())
        env[k] = os.path.expanduser(v)
    return {"run": run, "env": env, "path": path}


# --------------------------------------------------------------------------- #
# What to run                                                                  #
# --------------------------------------------------------------------------- #

def _globs(v) -> list[str]:
    return [v] if isinstance(v, str) else list(v or [])


def select_files(run: dict, keys: list[str], only: set[str] | None) -> list[Path]:
    files = sorted({p for g in _globs(run["files"]) for p in HERE.glob(g)
                    if p.is_file() and p.suffix == ".py"})
    skip = _globs(run["skip"])
    files = [p for p in files if not any(fnmatch.fnmatch(p.name, s) for s in skip)]
    if keys:
        files = [p for p in files if any(k in p.stem for k in keys)]
    if only is not None:
        files = [p for p in files if p.stem in only
                 or any(j.startswith(p.stem + "[") for j in only)]
    return files


def jobs_for(path: Path, run: dict, env: dict) -> list[tuple[str, dict]]:
    """``[(name, env), ...]``: one job, or one per backend."""
    if (run["split_backends"] and env.get("MS") and env.get("PS")
            and "_backend_matrix" in path.read_text(errors="ignore")):
        return [(f"{path.stem}[msv2]", {**env, "PS": None}),
                (f"{path.stem}[msv4]", {**env, "MS": None})]
    return [(path.stem, env)]


# --------------------------------------------------------------------------- #
# Running                                                                      #
# --------------------------------------------------------------------------- #

_COUNT = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)")


def outcome(log_tail: str, rc: int | None) -> dict:
    counts = {}
    for n, what in _COUNT.findall(log_tail):
        counts["error" if what.startswith("error") else what] = int(n)
    if rc is None:
        status = "TIMEOUT"
    elif rc == 0 or rc == 5:                     # 5: no tests collected
        status = "ok" if rc == 0 else "none"
    else:
        status = "FAIL"
    return {"status": status, "rc": rc, **counts}


def raise_open_files(n: int) -> None:
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        want = n if hard == resource.RLIM_INFINITY else min(n, hard)
        if want > soft:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
    except (ValueError, OSError) as exc:
        print(f"note: could not raise the open-file limit to {n}: {exc}")


def run_job(name: str, path: Path, env_over: dict, run: dict, outdir: Path) -> dict:
    env = dict(os.environ)
    env.setdefault("CUBEVIS_SRC", str(ROOT / "cubevis"))
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT), env.get("PYTHONPATH")]))
    for k, v in env_over.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    py = run["python"] or sys.executable
    cmd = [py, "-m", "pytest", str(path), *run["pytest_args"]]
    log = outdir / f"{name}.log"
    t0 = time.monotonic()
    with open(log, "w") as fh:
        fh.write("$ " + " ".join(cmd) + "\n\n")
        fh.flush()
        proc = subprocess.Popen(cmd, cwd=HERE, env=env, stdout=fh, stderr=subprocess.STDOUT)
        rc, peak = wait_with_peak(proc, run["timeout"])
        if rc is None:
            fh.write(f"\n\n*** run_suite.py: stopped after {run['timeout']} s ***\n")
    tail = log.read_text(errors="ignore")[-4000:].strip().splitlines()
    last = tail[-1] if tail else ""
    return {"name": name, "file": path.name, "seconds": round(time.monotonic() - t0, 1),
            "peak_mb": peak, "summary": last, **outcome(last, rc)}


def wait_with_peak(proc, timeout: float):
    """Wait for *proc* (killed after *timeout* s).  Returns ``(returncode or
    None if it was killed, peak resident memory in MiB or None)``: the
    child's own ``ru_maxrss`` from ``wait4`` (bytes on macOS, KiB on Linux).
    Processes the child starts itself and does not wait for (a remote
    kernel) are not counted."""
    deadline = time.monotonic() + timeout
    killed = False
    while True:
        pid, status, ru = os.wait4(proc.pid, os.WNOHANG)
        if pid:
            break
        if time.monotonic() > deadline and not killed:
            proc.kill()
            killed = True
        time.sleep(0.2)
    proc.returncode = os.waitstatus_to_exitcode(status)
    unit = 1 if sys.platform == "darwin" else 1024
    peak = round(ru.ru_maxrss * unit / 2 ** 20) if ru.ru_maxrss else None
    return (None if killed else proc.returncode), peak


# --------------------------------------------------------------------------- #
# Reporting                                                                    #
# --------------------------------------------------------------------------- #

def previous_results(base: Path, current: Path) -> dict | None:
    runs = sorted(p for p in base.glob("*/results.json") if p.parent != current)
    if not runs:
        return None
    try:
        return json.loads(runs[-1].read_text())
    except (OSError, ValueError):
        return None


def compare(prev: dict | None, now: list[dict]) -> list[str]:
    if not prev:
        return ["(no earlier run in this outdir to compare with)"]
    before = {r["name"]: r for r in prev.get("results", [])}
    lines = [f"Compared with {prev.get('stamp', '?')}:"]
    for r in now:
        b = before.get(r["name"])
        if b is None:
            continue
        was, is_ = b["status"], r["status"]
        if was == is_ and b.get("failed", 0) == r.get("failed", 0) and b.get("error", 0) == r.get("error", 0):
            continue
        lines.append(f"  {r['name']}: {was} ({b.get('summary', '')}) -> {is_} ({r['summary']})")
    if len(lines) == 1:
        lines.append("  no change")
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-c", "--config", help="the setup (default: ./visplot-tests.toml, "
                    f"then this directory's, then {USER_CONFIG})")
    ap.add_argument("--init", action="store_true", help="write a setup to edit, and stop")
    ap.add_argument("-k", action="append", default=[], metavar="TEXT",
                    help="only files whose names contain TEXT (repeatable)")
    ap.add_argument("--failed", action="store_true", help="only what failed in the last run")
    ap.add_argument("--list", action="store_true", help="show what would run, and stop")
    args = ap.parse_args(argv)

    if args.init:
        dest = Path(args.config).expanduser() if args.config else Path.cwd() / CONFIG_NAMES[0]
        if dest.exists():
            print(f"{dest} exists; not overwritten")
            return 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(TEMPLATE)
        print(f"wrote {dest}: edit it, then run python {Path(__file__).name}")
        return 0

    cfg_path = find_config(args.config)
    if cfg_path is None or not cfg_path.is_file():
        print("no setup found: python run_suite.py --init writes one to edit")
        return 2
    cfg = load_config(cfg_path)
    run, env = cfg["run"], cfg["env"]
    base = Path(os.path.expanduser(run["outdir"]))

    only = None
    if args.failed:
        prev = previous_results(base, Path("/nonexistent"))
        if not prev:
            print(f"no earlier run in {base}")
            return 2
        only = {r["name"] for r in prev["results"] if r["status"] in ("FAIL", "TIMEOUT")}
        if not only:
            print("nothing failed last time")
            return 0

    files = select_files(run, args.k, only)
    jobs = [(name, p, e) for p in files for name, e in jobs_for(p, run, env)]
    if only is not None:
        jobs = [j for j in jobs if j[0] in only or j[0] == j[1].stem]

    print(f"setup: {cfg_path}")
    for k, v in env.items():
        print(f"  {k}={v}")
        if k in ("MS", "PS") and not os.path.exists(v):
            print(f"  ** {k} does not exist: tests that need it will skip")
    if args.list:
        for name, p, e in jobs:
            dropped = [k for k, v in e.items() if v is None]
            print(f"{name}" + (f"   (without {', '.join(dropped)})" if dropped else ""))
        print(f"{len(jobs)} runs")
        return 0

    raise_open_files(int(run["open_files"]))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = base / stamp
    out.mkdir(parents=True, exist_ok=True)
    (out / "setup.toml").write_text(cfg_path.read_text())
    print(f"logs: {out}\n")

    results = []
    for i, (name, p, e) in enumerate(jobs, 1):
        print(f"[{i}/{len(jobs)}] {name} ...", end=" ", flush=True)
        r = run_job(name, p, e, run, out)
        results.append(r)
        mem = f", peak {r['peak_mb'] / 1024:.1f} GiB" if r.get("peak_mb") else ""
        print(f"{r['status']}  {r['summary']}  ({r['seconds']:.0f} s{mem})", flush=True)
        # Written as it goes: a run stopped part way still has its results.
        (out / "results.json").write_text(json.dumps(
            {"stamp": stamp, "setup": str(cfg_path), "results": results}, indent=1))

    bad = [r for r in results if r["status"] in ("FAIL", "TIMEOUT")]
    lines = [f"{r['name']}: {r['status']}  {r['summary']}" for r in results]
    lines += ["", f"{len(results)} runs, {len(bad)} with failures or timeouts"]
    peaks = sorted((r for r in results if r.get("peak_mb")), key=lambda r: -r["peak_mb"])
    if peaks:
        lines += ["Largest peak memory (one process per file):"]
        lines += [f"  {r['peak_mb'] / 1024:6.1f} GiB  {r['name']}" for r in peaks[:5]]
    lines += [f"  {r['name']}  ({out / (r['name'] + '.log')})" for r in bad]
    lines += [""] + compare(previous_results(base, out), results) + ["DONE"]
    (out / "summary.txt").write_text("\n".join(lines) + "\n")
    print("\n" + "\n".join(lines[len(results) + 1:]))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
