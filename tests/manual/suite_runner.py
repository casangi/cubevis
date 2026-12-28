"""The machinery of the manual-test runners (``tests/manual/<suite>/run_suite.py``):
one test file, one process; the setup in a TOML file; a log per file, a
summary, and what changed since the last run.

Each suite's ``run_suite.py`` describes itself with a ``Suite`` -- its name
(which names the setup file and the default output folder), the setup
template ``--init`` writes, its defaults, which setup values are paths to
check, how a test file becomes one or more runs, and any runs that are not
pytest files (calplot's browser check) -- and calls ``main``.  The command
line is the same for every suite (``--init``, ``-k``, ``--failed``,
``--list``, ``-c``); see a suite's ``run_suite.py`` for its setup.

Factored out of visplot's ``run_suite.py`` (2026-12-11) when calplot got
one (2026-12-17); visplot's behaves as before.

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
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parents[2]          # tests/manual -> repo root

#: what pytest's last line reports
_COUNT = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)")

PYTEST_ARGS = ["-q", "-rfE", "-p", "no:cacheprovider"]

#: the settings that point the tests at a kernel on another computer; with
#: ``[run] remote = false`` (or ``--no-remote``) they are left out of every
#: run, the setup's and any already in the environment alike
REMOTE_ENV = ("CUBEVIS_TEST_KERNEL", "CUBEVIS_TEST_KERNEL_MS", "CUBEVIS_TEST_KERNEL_PS",
              "CUBEVIS_TEST_KERNEL_CALTABLES")


@dataclass
class Job:
    """One run: a pytest file (``path``) or a command of its own (``cmd``:
    ``fn(python, outdir) -> command line``, *outdir* being this run's log
    folder).  A command reports like pytest: its last line counts what
    passed and failed; exit status 0 ok, 5 nothing run, else failed."""
    name: str
    path: Path
    env: dict
    cmd: Optional[Callable[[str, Path], list]] = None


@dataclass
class Suite:
    """What a suite's ``run_suite.py`` says about itself.

    name : "visplot", "calplot": the setup file is ``<name>-tests.toml``,
        the default output folder ``~/<name>-test-runs``.
    here : the folder of the tests (and of ``run_suite.py``).
    template : what ``--init`` writes.
    run_defaults : the ``[run]`` keys and their defaults, beyond the common
        ones (files, skip, outdir, open_files, timeout, python, pytest_args).
    check_paths : ``[env]`` keys naming data; a missing one is reported.
    jobs_for : ``fn(path, run, env) -> [(name, env), ...]`` -- default one
        run per file.
    extra_jobs : ``fn(cfg) -> [Job, ...]`` -- runs that are not test files.
    describe : ``fn(cfg) -> [line, ...]`` -- more to say about the setup.
    fetch : ``fn(cfg) -> int`` -- get or make the data the setup names
        (``--fetch``; offered only when given).  0: all there.
    """
    name: str
    here: Path
    template: str
    run_defaults: dict = field(default_factory=dict)
    check_paths: tuple = ()
    jobs_for: Optional[Callable] = None
    extra_jobs: Optional[Callable] = None
    describe: Optional[Callable] = None
    fetch: Optional[Callable] = None

    @property
    def config_name(self) -> str:
        return f"{self.name}-tests.toml"

    @property
    def user_config(self) -> Path:
        return Path.home() / ".config" / "cubevis" / self.config_name


# --------------------------------------------------------------------------- #
# Configuration                                                                #
# --------------------------------------------------------------------------- #

def find_config(suite: Suite, given: str | None) -> Path | None:
    if given:
        return Path(given).expanduser().resolve()
    for d in (Path.cwd(), suite.here):
        if (d / suite.config_name).is_file():
            return (d / suite.config_name).resolve()
    return suite.user_config if suite.user_config.is_file() else None


def load_config(suite: Suite, path: Path) -> dict:
    import tomllib
    with open(path, "rb") as fh:
        cfg = tomllib.load(fh)
    run = {"files": "test_*.py", "skip": [], "outdir": f"~/{suite.name}-test-runs",
           "open_files": 8192, "timeout": 1800, "python": "",
           "pytest_args": list(PYTEST_ARGS), "remote": True, **suite.run_defaults}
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
    return {"run": run, "env": env, "path": path, "raw": cfg}


# --------------------------------------------------------------------------- #
# What to run                                                                  #
# --------------------------------------------------------------------------- #

def _globs(v) -> list[str]:
    return [v] if isinstance(v, str) else list(v or [])


def select_files(suite: Suite, run: dict, keys: list[str], only: set[str] | None) -> list[Path]:
    files = sorted({p for g in _globs(run["files"]) for p in suite.here.glob(g)
                    if p.is_file() and p.suffix == ".py"})
    skip = _globs(run["skip"])
    files = [p for p in files if not any(fnmatch.fnmatch(p.name, s) for s in skip)]
    if keys:
        files = [p for p in files if any(k in p.stem for k in keys)]
    if only is not None:
        files = [p for p in files if p.stem in only
                 or any(j.startswith(p.stem + "[") for j in only)]
    return files


def select_jobs(suite: Suite, cfg: dict, keys: list[str], only: set[str] | None) -> list[Job]:
    run, env = cfg["run"], cfg["env"]
    split = suite.jobs_for or (lambda path, run, env: [(path.stem, env)])
    jobs = [Job(name, p, e) for p in select_files(suite, run, keys, only)
            for name, e in split(p, run, env)]
    if only is not None:
        jobs = [j for j in jobs if j.name in only or j.name == j.path.stem]
    for j in (suite.extra_jobs(cfg) if suite.extra_jobs else []):
        if keys and not any(k in j.name for k in keys):
            continue
        if only is not None and j.name not in only:
            continue
        jobs.append(j)
    return jobs


# --------------------------------------------------------------------------- #
# Fetching (for a suite's ``fetch``)                                           #
# --------------------------------------------------------------------------- #

def is_url(s: str) -> bool:
    return str(s).split(":", 1)[0] in ("http", "https", "file")


def sha256(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download(url: str, dest_dir: Path, *, digest: str | None = None,
             name: str | None = None) -> Path:
    """*url* into *dest_dir* (kept: a second call with the file there and
    its digest right does nothing).  Checks the SHA-256 *digest* if given;
    a wrong one removes the file and raises."""
    import shutil
    import urllib.request
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / (name or url.rstrip("/").rsplit("/", 1)[-1])
    if out.exists() and (digest is None or sha256(out) == digest):
        print(f"  have {out}")
        return out
    part = out.with_name(out.name + ".part")
    print(f"  fetching {url}", flush=True)
    t0, done = time.monotonic(), 0
    with urllib.request.urlopen(url) as r, open(part, "wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        while True:
            block = r.read(1 << 20)
            if not block:
                break
            fh.write(block)
            done += len(block)
            if total and sys.stdout.isatty():
                print(f"\r    {done / 2**20:,.0f} of {total / 2**20:,.0f} MiB", end="", flush=True)
    if total and sys.stdout.isatty():
        print()
    if digest is not None and sha256(part) != digest:
        part.unlink()
        raise RuntimeError(f"{url}: the download's SHA-256 is not {digest}")
    shutil.move(part, out)
    print(f"  got {out.name} ({done / 2**20:,.1f} MiB, {time.monotonic() - t0:.0f} s)")
    return out


def extract(archive: Path, dest: Path) -> list[str]:
    """A .tgz / .tar(.gz) or .zip into *dest*; the top-level names."""
    import tarfile
    import zipfile
    dest.mkdir(parents=True, exist_ok=True)
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
            z.extractall(dest)
    else:
        with tarfile.open(archive) as t:
            names = t.getnames()
            try:
                t.extractall(dest, filter="data")
            except TypeError:                        # Python before 3.12 lacks filter=
                t.extractall(dest)
    return sorted({n.split("/", 1)[0] for n in names if n and not n.startswith("__MACOSX")})


def run_logged(cmd: list, log: Path, *, cwd: Path | None = None, env: dict | None = None) -> int:
    """*cmd*, its output in *log* (and its last lines on the screen if it fails)."""
    log.parent.mkdir(parents=True, exist_ok=True)
    print(f"  running {' '.join(str(c) for c in cmd[:3])} ... (log: {log})", flush=True)
    with open(log, "w") as fh:
        fh.write("$ " + " ".join(str(c) for c in cmd) + "\n\n")
        fh.flush()
        rc = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, stdout=fh,
                            stderr=subprocess.STDOUT).returncode
    if rc:
        tail = log.read_text(errors="ignore").strip().splitlines()[-12:]
        print("\n".join("    " + t for t in tail))
    return rc


# --------------------------------------------------------------------------- #
# Running                                                                      #
# --------------------------------------------------------------------------- #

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


def run_job(suite: Suite, job: Job, run: dict, outdir: Path) -> dict:
    env = dict(os.environ)
    env.setdefault("CUBEVIS_SRC", str(ROOT / "cubevis"))
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT), env.get("PYTHONPATH")]))
    for k, v in job.env.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    if not run["remote"]:
        for k in REMOTE_ENV:
            env.pop(k, None)
    py = run["python"] or sys.executable
    cmd = job.cmd(py, outdir) if job.cmd else [py, "-m", "pytest", str(job.path), *run["pytest_args"]]
    log = outdir / f"{job.name}.log"
    t0 = time.monotonic()
    with open(log, "w") as fh:
        fh.write("$ " + " ".join(cmd) + "\n\n")
        fh.flush()
        proc = subprocess.Popen(cmd, cwd=suite.here, env=env, stdout=fh, stderr=subprocess.STDOUT)
        rc, peak = wait_with_peak(proc, run["timeout"])
        if rc is None:
            fh.write(f"\n\n*** run_suite.py: stopped after {run['timeout']} s ***\n")
    tail = log.read_text(errors="ignore")[-4000:].strip().splitlines()
    last = tail[-1] if tail else ""
    return {"name": job.name, "file": job.path.name, "seconds": round(time.monotonic() - t0, 1),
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


def main(suite: Suite, argv=None, description: str = "") -> int:
    script = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else "run_suite.py"
    ap = argparse.ArgumentParser(description=description,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-c", "--config", help=f"the setup (default: ./{suite.config_name}, "
                    f"then this directory's, then {suite.user_config})")
    ap.add_argument("--init", action="store_true", help="write a setup to edit, and stop")
    ap.add_argument("-k", action="append", default=[], metavar="TEXT",
                    help="only files whose names contain TEXT (repeatable)")
    ap.add_argument("--failed", action="store_true", help="only what failed in the last run")
    ap.add_argument("--list", action="store_true", help="show what would run, and stop")
    rem = ap.add_mutually_exclusive_group()
    rem.add_argument("--no-remote", dest="remote", action="store_false", default=None,
                     help="leave out the remote-kernel settings for this run, whatever "
                          "[run] remote says")
    rem.add_argument("--remote", dest="remote", action="store_true", default=None,
                     help="use them for this run, whatever [run] remote says")
    if suite.fetch:
        ap.add_argument("--fetch", action="store_true",
                        help="get or make the data the setup names, and stop")
    args = ap.parse_args(argv)

    if args.init:
        dest = Path(args.config).expanduser() if args.config else Path.cwd() / suite.config_name
        if dest.exists():
            print(f"{dest} exists; not overwritten")
            return 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(suite.template)
        print(f"wrote {dest}: edit it, then run python {script}")
        return 0

    cfg_path = find_config(suite, args.config)
    if cfg_path is None or not cfg_path.is_file():
        print(f"no setup found: python {script} --init writes one to edit")
        return 2
    cfg = load_config(suite, cfg_path)
    if getattr(args, "fetch", False):
        print(f"setup: {cfg_path}")
        rc = suite.fetch(cfg)
        print("fetch: done; now: python " + script if rc == 0 else
              "fetch: not everything could be got or made (above)")
        return rc
    if args.remote is not None:
        cfg["run"]["remote"] = args.remote
    run, env = cfg["run"], cfg["env"]
    run["remote"] = bool(run["remote"])
    if not run["remote"]:
        for k in REMOTE_ENV:
            env.pop(k, None)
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

    jobs = select_jobs(suite, cfg, args.k, only)

    print(f"setup: {cfg_path}")
    for k, v in env.items():
        print(f"  {k}={v}")
        if k in suite.check_paths and not os.path.exists(v):
            print(f"  ** {k} does not exist: tests that need it will skip")
    if not run["remote"]:
        print("  remote = false: no remote kernel (" + ", ".join(REMOTE_ENV)
              + " left out): kernel tests run on this computer or skip")
    for line in (suite.describe(cfg) if suite.describe else []):
        print(line)
    if args.list:
        for j in jobs:
            dropped = [k for k, v in j.env.items() if v is None]
            print(f"{j.name}" + (f"   (without {', '.join(dropped)})" if dropped else ""))
        print(f"{len(jobs)} runs")
        return 0

    raise_open_files(int(run["open_files"]))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = base / stamp
    out.mkdir(parents=True, exist_ok=True)
    (out / "setup.toml").write_text(cfg_path.read_text())
    print(f"logs: {out}\n")

    results = []
    for i, job in enumerate(jobs, 1):
        print(f"[{i}/{len(jobs)}] {job.name} ...", end=" ", flush=True)
        r = run_job(suite, job, run, out)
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
