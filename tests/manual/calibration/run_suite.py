#!/usr/bin/env python3
"""Run the calibration manual tests from a saved setup: one file, one process.

As visplot's and calplot's runners (``../visplot/run_suite.py``,
``../calplot/run_suite.py``), with the same command line, for
``tests/manual/calibration``::

    python run_suite.py --init                 # write calibration-tests.toml here; edit it
    python run_suite.py                        # run everything it names
    python run_suite.py -k onthefly            # only files whose names contain this
    python run_suite.py --failed               # again, only what failed last time
    python run_suite.py --list                 # what would run, and with what
    python run_suite.py --no-remote            # this once, the kernel tests on this computer
    python run_suite.py --fetch                # get or make the tables the setup names

The setup names:

* the interpreter (``[run] python``).  The tests against ``applycal`` need
  **casatasks and xarray-ms in the same Python** (casatasks runs CASA's
  code, xarray-ms is how visplot reads the result); without them, only the
  checks that need no CASA run, and the rest skip.  The setup's summary
  says what the interpreter has.
* ``CALTABLES``: the folder calplot's tests use too, holding ``sim/`` (the
  simulated MS and its tables, ``make_caltables.py``) and ``tl016b/`` (the
  TL016B tables).  ``--fetch`` fills it as calplot's runner does (its
  ``[fetch]`` section is the same), so one folder serves both.
* ``TL016B_MS``: the MS the TL016B tables came from, for the harness's
  TL016B tests (each TL016B table against ``applycal`` on it).  Left out:
  they skip.
* the kernel for ``test_calibration_onthefly_remote.py``:
  ``CUBEVIS_TEST_KERNEL`` (default ``python3``, a kernel on this computer,
  which must see ``CALTABLES`` at the same path).  A kernel on another
  computer also needs ``CUBEVIS_TEST_KERNEL_CALTABLES``: the same folder as
  that computer sees it.  ``[run] remote = false`` (or ``--no-remote``)
  leaves both out, so the kernel tests run on this computer.  The kernel's
  Python needs casatasks and xarray-ms as well.

Each run writes ``<outdir>/<stamp>/``: a log per file, ``summary.txt``, and
``results.json``; the summary ends with what changed since the previous
run in the same outdir.  CASA's own logs (``casa-*.log``) go to this
folder, where the tests run.

The machinery is shared with the other runners (``../suite_runner.py``).
Needs only the standard library (Python >= 3.11, for tomllib) and pytest.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))                 # tests/manual: suite_runner
from suite_runner import Suite, main as _main        # noqa: E402

TEMPLATE = '''\
# calibration manual tests: the setup run_suite.py runs them with.
# Relative paths are relative to this file.  Edit, then: python run_suite.py

[env]
# The folder of tables calplot's tests use too (python run_suite.py --fetch):
#   sim/     the simulated MS and its tables (make_caltables.py)
#   tl016b/  the TL016B tables
CALTABLES = "caltables"
# The MS the TL016B tables came from: each TL016B table against applycal
# on it.  Left out: those tests skip.
# TL016B_MS = "tl016b.ms"
# The kernel of test_calibration_onthefly_remote.py.  Left out: "python3",
# a kernel on this computer.  A kernel on another computer also needs the
# tables folder as that computer sees it.  [run] remote = false leaves both
# out for every run (--no-remote / --remote for one run).
# CUBEVIS_TEST_KERNEL = "zuul06-visplot-devel"
# CUBEVIS_TEST_KERNEL_CALTABLES = "/home/zuul06-2/dschieb/casa/caltables"
# Anything else here is passed to the tests as is.

[run]
files = "test_*.py"          # a glob, or a list of globs
skip = []                    # globs of files never to run
outdir = "~/calibration-test-runs"
open_files = 8192            # ulimit -n for the tests
timeout = 1800               # seconds per run
# The interpreter; empty: the one running this.  It needs casatasks AND
# xarray-ms (with cubevis's own requirements) for the tests against
# applycal: a casa6 build's Python with cubevis's requirements installed,
# or a venv with  pip install casatools casatasks casadata xarray-ms ...
python = ""
pytest_args = ["-q", "-rfEs", "-p", "no:cacheprovider"]
remote = true

[fetch]
# python run_suite.py --fetch: fill CALTABLES, as calplot's runner does
# (the same keys; see tests/manual/calplot/run_suite.py --init).  What is
# there is left alone.  sim/ needs an interpreter with casatools and
# casatasks: casa_python, or [run] python when empty.
casa_python = ""
make_sim = true
# tl016b_tgz = ""            # default: the archive on casa.nrao.edu
'''

#: the modules the tests use, and what is lost without each
NEEDED = (("casatasks", "the tests against applycal skip"),
          ("casatools", "the tests against applycal skip"),
          ("xarray_ms", "the on-the-fly tests skip (visplot reads the result with it)"),
          ("arcae", "everything but the Cal Library checks skips"),
          ("bokeh", "visplot itself cannot be built (test_visplot_with_a_kernel fails)"),
          ("jupyter_client", "the kernel tests skip"))

_PROBE = r"""
import importlib.util, json, sys
mods = %r
out = {m: importlib.util.find_spec(m) is not None for m in mods}
specs = {}
try:
    from jupyter_client.kernelspec import KernelSpecManager
    m = KernelSpecManager()
    for name in m.find_kernel_specs():
        try:
            specs[name] = m.get_kernel_spec(name).argv[0]
        except Exception:
            pass
except Exception:
    pass
print(json.dumps({"modules": out, "kernels": specs, "exe": sys.executable}))
"""


def _probe(py: str, mods) -> dict | None:
    try:
        r = subprocess.run([py, "-c", _PROBE % (tuple(mods),)], capture_output=True,
                           text=True, timeout=300, cwd=str(HERE))
        return json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None


def describe(cfg: dict) -> list:
    """What the setup will find: the interpreter's modules, the tables,
    the kernel and whether its Python can run the remote tests."""
    lines = []
    py = os.path.expanduser(cfg["run"]["python"] or sys.executable)
    got = _probe(py, [m for m, _ in NEEDED])
    if got is None:
        lines.append(f"  ** could not run {py}")
        return lines
    missing = [(m, why) for m, why in NEEDED if not got["modules"].get(m)]
    lines.append(f"  python: {got['exe']}"
                 + ("" if missing else " (casatasks, xarray-ms and the rest: all there)"))
    for m, why in missing:
        lines.append(f"  ** no {m} in it: {why}")
    env = cfg["env"]
    root = env.get("CALTABLES")
    if not root:
        lines.append("  ** no CALTABLES: only the checks that need no tables run")
    else:
        sim = os.path.join(root, "sim")
        if os.path.isdir(os.path.join(sim, "sim.ms")):
            tabs = sorted(p for p in os.listdir(sim)
                          if p != "sim.ms" and os.path.exists(os.path.join(sim, p, "table.dat")))
            lines.append(f"  sim/: sim.ms and {len(tabs)} tables ({', '.join(tabs)})")
        else:
            lines.append("  ** no sim/sim.ms in CALTABLES: the tests against applycal skip "
                         "(python run_suite.py --fetch makes it)")
    tl = env.get("TL016B_MS")
    if not tl:
        lines.append("  (no TL016B_MS: the harness's TL016B tests skip)")
    elif not os.path.isdir(tl):
        lines.append(f"  ** TL016B_MS {tl} is not there: the harness's TL016B tests skip")
    kernel = env.get("CUBEVIS_TEST_KERNEL") or "python3"
    exe = (got.get("kernels") or {}).get(kernel)
    if exe is None:
        lines.append(f"  ** no Jupyter kernel {kernel!r} for {py}: the kernel tests skip")
    elif env.get("CUBEVIS_TEST_KERNEL"):
        where = env.get("CUBEVIS_TEST_KERNEL_CALTABLES")
        lines.append(f"  kernel {kernel!r}" + (f", its tables at {where}" if where else
                     " (no CUBEVIS_TEST_KERNEL_CALTABLES: it must see CALTABLES at the "
                     "same path)"))
    else:
        if exe in ("python", "python3"):
            exe = py                                   # the kernel of this interpreter
        k = _probe(exe, ["casatasks", "xarray_ms"]) if os.path.isabs(exe) else None
        if k is None:
            lines.append(f"  kernel {kernel!r} ({exe}): could not check its Python")
        else:
            lack = [m for m, ok in k["modules"].items() if not ok]
            lines.append(f"  kernel {kernel!r}: {k['exe']}" + (
                f"  ** without {', '.join(lack)}: the kernel tests fail (or skip, "
                "without them here)" if lack else ""))
    return lines


def _calplot_runner():
    """calplot's run_suite.py, for its --fetch (the same CALTABLES)."""
    path = HERE.parent / "calplot" / "run_suite.py"
    spec = importlib.util.spec_from_file_location("_calplot_run_suite", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fetch(cfg: dict) -> int:
    """``--fetch``: calplot's, on this setup's CALTABLES and ``[fetch]``."""
    return _calplot_runner().fetch(cfg)


SUITE = Suite(name="calibration", here=HERE, template=TEMPLATE,
              run_defaults={"timeout": 1800, "pytest_args": ["-q", "-rfEs", "-p",
                                                             "no:cacheprovider"]},
              check_paths=("CALTABLES", "TL016B_MS"),
              describe=describe, fetch=fetch)


def main(argv=None) -> int:
    return _main(SUITE, argv, description=__doc__.split("\n\n")[0])


if __name__ == "__main__":
    sys.exit(main())
