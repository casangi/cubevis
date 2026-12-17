#!/usr/bin/env python3
"""Run the calplot manual tests from a saved setup: one file, one process.

As visplot's runner (``tests/manual/visplot/run_suite.py``), with the same
command line, for ``tests/manual/calplot``::

    python run_suite.py --init                 # write calplot-tests.toml here; edit it
    python run_suite.py                        # run everything it names
    python run_suite.py -k caltab -k grid      # only runs whose names contain these
    python run_suite.py --failed               # again, only what failed last time
    python run_suite.py --list                 # what would run, and with what

The setup names the tables (``CALTABLES``: a folder holding ``tl016b/``
from caltables.tgz and ``sim/`` from ``make_caltables.py``), the
interpreter, and the browser check.  Without the tables, the tests of real
and simulated tables skip and the rest run on synthetic tables; without
casatools in the interpreter, the comparisons with CASA's own reads skip.

Besides the test files, the setup can run ``cal_grid_browser_check.py``
(calplot C1a in Chromium) on chosen tables, as one more run named
``cal_grid_browser_check``; its screenshots go beside its log.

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
from suite_runner import Job, Suite, main as _main   # noqa: E402

TEMPLATE = '''\
# calplot manual tests: the setup run_suite.py runs them with.
# Relative paths are relative to this file.  Edit, then: python run_suite.py

[env]
# A folder holding the tables (see test_caltab.py):
#   tl016b/  caltables.tgz from devel/tools/calplot/tl016b_caltables.py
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

[browser]
# cal_grid_browser_check.py: each table as a grid of antennas in Chromium.
enabled = true
# Tables, relative to CALTABLES (or absolute).
tables = ["tl016b/cal1.apcal", "tl016b/tl016b.bpass", "tl016b/cal1.dcal",
          "tl016b/tl016b.gff", "tl016b/tl016b.tsys", "tl016b/tl016b.accor"]
views = [0]                  # which of each table's default views (0: the first)
chrome = ""                  # Chrome / Chromium executable or .app; empty: Google Chrome
'''

BROWSER_DEFAULTS = {"enabled": False, "tables": [], "views": [0], "chrome": ""}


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
    """The browser check: one run per view, over every table of the setup."""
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
            n = len([p for p in os.listdir(d) if os.path.isdir(os.path.join(d, p))]) \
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


SUITE = Suite(name="calplot", here=HERE, template=TEMPLATE, run_defaults={"timeout": 900},
              check_paths=("CALTABLES",), extra_jobs=extra_jobs, describe=describe)


def main(argv=None) -> int:
    return _main(SUITE, argv, description=__doc__.split("\n\n")[0])


if __name__ == "__main__":
    sys.exit(main())
