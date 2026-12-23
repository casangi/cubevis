# Creating an environment for testing

``visplot`` requires:

- ``xarray-ms``, the current version of which is currently built with ``pyarrow=23``
- ``zarr``
- ``dask``
- ``datashader``

The issue that can arise is version skew for ``libprotobuf`` between the ``xarray-ms`` backend for ``xarray`` and ``casatools``. I build my development version of ``casatools`` using [casa6-dev](https://github.com/schiebel/casa6-dev) which uses ``pixi``. This ``pixi`` build setup includes the dependency for the version of ``pyarrow`` to ensure that ``casatools`` is built with the same version. Then to ensure that the right version of ``libprotobuf`` is installed for my testing environment, I use:

```bash
PROTOBUF_VER=$(cd ~/develop/casa/casa6-dev && pixi list 2>/dev/null | awk '$1=="libprotobuf"{print $2; exit}') && \
    mamba create -n ms4-py312 python=3.12 ipython websockets anywidget bokeh=3.9 scipy regions certifi xarray zarr \
    'pyarrow=23' "libprotobuf=$PROTOBUF_VER" dask datashader pytest nodejs
```

Running tests in this directory requires many file descriptors so you must do the equivalent of:

```bash
bash$ ulimit -n 4096 && MS=sis14_twhya_calibrated_flagged.ms python3 test_visibility_raster.py
```

# Running the tests: `run_suite.py`

`run_suite.py` runs every test file in its own process, from a setup saved in a TOML file instead of shell history:

```bash
cd tests/manual/visplot
python run_suite.py --init      # writes visplot-tests.toml here (git ignores it); edit MS, PS, the kernel, ...
python run_suite.py             # everything
python run_suite.py -k drawers  # only files whose names contain "drawers" (repeatable)
python run_suite.py --failed    # only what failed last time
python run_suite.py --list      # what would run, with what
```

`--init -c ~/.config/cubevis/visplot-tests.toml` keeps the setup outside the checkout; the runner finds it there too.

**No remote kernel for a while?** Set `remote = false` in the setup's `[run]` section: the remote-kernel settings (`CUBEVIS_TEST_KERNEL`, `CUBEVIS_TEST_KERNEL_MS`, `CUBEVIS_TEST_KERNEL_PS`) stay in the file but are left out of every run, including any set in your shell, so the kernel tests run as when they are not given: on a kernel on this computer (`python3`), or skipped. `--no-remote` does the same for one run, and `--remote` the opposite.

Run as one pytest process, the suite with the TW Hya data grows past what a laptop has. One process per file keeps the peak at one file's needs: the frame cache, the plotters, the reads. The runner also:

- raises the open-file limit itself, so no `ulimit -n` is needed;
- stops a file that runs too long;
- gives `_backend_matrix` files one process per backend.

Each run's logs, `summary.txt` and `results.json` go in a directory of their own under `outdir`. The summary ends with what changed since the previous run.

# Benchmarks: `run_bench.py`

`run_bench.py` times visplot the way a user waits for it: the GUI with a live kernel (as `devel/tools/visplot_headless/serve.py` runs it), opened in headless Chromium, with a list of actions per case (Plot, a preset button, a step, a zoom). An action is timed from the click or key until the page is quiet: the busy indicator off and no image updated for a while. Set up the same way as the tests:

```bash
cd tests/manual/visplot
python run_bench.py --init           # writes visplot-bench.toml here (git ignores it); edit the data and cases
python run_bench.py                  # every case, `repeat` times (each a fresh server and browser)
python run_bench.py -k vlba          # only cases whose names contain "vlba" (repeatable)
python run_bench.py --repeat 1       # a quick pass
python run_bench.py --list           # what would run, with what
```

It needs Playwright with Chromium (or `chrome = ...` in the setup for an installed browser). Each repeat is a cold start; list an action twice to time it warm too. Besides the actions it records the server's start-up and the page's first load, the server's peak memory and its memory after each action (what a session keeps), the `visplot timing:` lines, the longest "event loop blocked" time (issue #45) and a screenshot after each action, to check that the view timed is the one meant. A server that dies during a case (out of memory, say) is reported as `SERVER EXITED`. `summary.txt` gives medians and compares them with the previous run in the same `outdir`, marking changes over `flag_change` (20 %). Run it on the machine and window size that matter: render size follows the viewport.

## ngVLA-shaped data: `make_ngvla_ms.py`

No ngVLA data exist yet.  `make_ngvla_ms.py` writes a synthetic MSv2 with the main array's 214 antennas (22 791 baselines; a core, spiral arms and mid baselines out to ~1000 km, in outline), calibrator and target scans with Earth-rotation uv tracks, a resolved source, drifting antenna phases, a bandpass, noise, and a few things to find (flagged edge channels, an antenna flagged in one scan, unflagged RFI, a phase jump).  The baseline count is fixed; windows, channels, correlations and integrations scale with `--size` (or set them one by one):

```bash
python make_ngvla_ms.py --list                          # sizes: rows, samples, disk
python make_ngvla_ms.py --size small ngvla_small.ms     # ~1 GB, ~3x TW Hya's samples
```

It writes in pieces, so memory stays small whatever the size, and stops early if the disk is short.  `run_bench.py --init` has `ngvla` cases that use it.

`run_suite.py` also records each file's peak memory (its own process, from `wait4`) and lists the largest in `summary.txt`.
