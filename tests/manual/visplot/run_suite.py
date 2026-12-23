#!/usr/bin/env python3
"""Run the visplot manual tests from a saved setup: one file, one process.

The setup (data sets, remote kernel, cache size, ...) lives in a TOML file,
not in shell history (Darrell, 2026-12-11)::

    python run_suite.py --init                 # write visplot-tests.toml here; edit it
    python run_suite.py                        # run everything it names
    python run_suite.py -k drawers -k prefs    # only files whose names contain these
    python run_suite.py --failed               # again, only what failed last time
    python run_suite.py --list                 # what would run, and with what
    python run_suite.py --no-remote            # this once, no remote kernel ([run] remote)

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

The machinery is shared with calplot's runner (``../suite_runner.py``,
2026-12-17); this file says what is visplot's: the setup, and the split by
backend.

Needs only the standard library (Python >= 3.11, for tomllib) and pytest.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))                 # tests/manual: suite_runner
from suite_runner import Suite, main as _main        # noqa: E402

TEMPLATE = '''\
# visplot manual tests: the setup run_suite.py runs them with.
# Relative paths are relative to this file.  Edit, then: python run_suite.py

[env]
# The data the tests read (see README.md in this directory).
MS = "sis14_twhya_calibrated_flagged.ms"
PS = "sis14_twhya_calibrated_flagged.ps.zarr"
# The remote-kernel tests; leave these out (or set [run] remote = false)
# to run them on a kernel on this computer instead.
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
# false: leave out the remote-kernel settings (CUBEVIS_TEST_KERNEL,
# CUBEVIS_TEST_KERNEL_MS, CUBEVIS_TEST_KERNEL_PS) for every run, keeping them
# here; the kernel tests then run as when they are left out (on a kernel
# on this computer, or skipped).  --no-remote / --remote override this for one run.
remote = true
'''


def jobs_for(path: Path, run: dict, env: dict) -> list[tuple[str, dict]]:
    """``[(name, env), ...]``: one job, or one per backend."""
    if (run["split_backends"] and env.get("MS") and env.get("PS")
            and "_backend_matrix" in path.read_text(errors="ignore")):
        return [(f"{path.stem}[msv2]", {**env, "PS": None}),
                (f"{path.stem}[msv4]", {**env, "MS": None})]
    return [(path.stem, env)]


SUITE = Suite(name="visplot", here=HERE, template=TEMPLATE,
              run_defaults={"split_backends": True}, check_paths=("MS", "PS"),
              jobs_for=jobs_for)


def main(argv=None) -> int:
    return _main(SUITE, argv, description=__doc__.split("\n\n")[0])


if __name__ == "__main__":
    sys.exit(main())
