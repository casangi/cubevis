"""What a kernel can run (``cubevis.setup.capabilities``; iclean design step
5b): the probe the launcher test runs in a kernel's context, and the
refusal before connecting when setup recorded that a kernel cannot run an
application.

    pytest tests/manual/setup/test_capabilities.py

The probe runs here in a subprocess: under this Python (CASA's packages
when it has them: the interactive clean cases skip without), and under a
Python with neither xarray-ms nor casatasks.  No kernel, no ssh.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys

import pytest

from cubevis.setup import capabilities as C
from cubevis.setup import launcher as L
from cubevis.setup import state as S
from cubevis.setup.steps import Ctx
from cubevis.setup.ui import UI

HAS_CASA = all(importlib.util.find_spec(m) for m in ("casatasks", "casatools", "casaconfig"))
HAS_CASADATA = importlib.util.find_spec("casadata") is not None
needs_casa = pytest.mark.skipif(not HAS_CASA, reason="casatasks, casatools and casaconfig")


def probe(python, cwd, env=None):
    """The probe's report, run as a launcher test runs it (stdin)."""
    r = subprocess.run([python, "-c", L.TEST_CODE], input=C.PROBE, capture_output=True,
                       text=True, cwd=str(cwd), env=env, timeout=120)
    rep = C.parse(r.stdout)
    assert rep is not None, r.stdout + r.stderr
    return rep


def clean_env(home, **more):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home)}
    env.update(more)
    return env


def test_parse_and_words():
    assert C.parse("noise\nCUBEVIS-CAPS {\"capabilities\": {\"iclean\": false}}\n") == {
        "capabilities": {"iclean": False}}
    assert C.parse("Traceback ...") is None and C.parse("CUBEVIS-CAPS {not json") is None
    assert C.describe(None) == "not known"
    assert C.describe({"visplot": True, "iclean": True}) == "visplot, interactive clean"
    assert C.describe({"visplot": False, "iclean": True}) == "interactive clean"
    assert C.describe({"visplot": False, "iclean": False}) == "neither visplot nor interactive clean"
    assert C.describe_data({"ready": True, "measurespath": "/d", "auto_update": True}) == \
        "in /d (auto-updated)"
    assert C.describe_data({"ready": False, "why": "/d does not exist"}) == "/d does not exist"


def test_a_python_without_either(tmp_path):
    """No xarray-ms, no casatasks: neither, each with why; no CASA data asked."""
    py = "/usr/bin/python3"
    if not os.path.exists(py) or subprocess.run(
            [py, "-c", "import importlib.util as u, sys; "
                       "sys.exit(any(u.find_spec(m) for m in ('xarray_ms', 'casatasks')))"]).returncode:
        pytest.skip("needs a Python without xarray-ms and casatasks")
    rep = probe(py, tmp_path, clean_env(tmp_path))
    assert rep["capabilities"] == {"visplot": False, "iclean": False}
    assert "casatasks is not installed" in rep["errors"]["iclean"]
    assert "xarray_ms" in rep["errors"]["visplot"] and rep["casa_data"] is None


@needs_casa
def test_no_casa_data_is_said_and_nothing_is_written(tmp_path):
    """A home without ~/.casa: interactive clean is there, its data is not --
    and the probe imports no casatools (no casa-*.log in the directory, no
    ~/.casa made)."""
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    rep = probe(sys.executable, work, clean_env(home))
    assert rep["capabilities"]["iclean"] is True and rep["versions"]["casatools"]
    d = rep["casa_data"]
    assert d["ready"] is False and d["measurespath"] == str(home / ".casa" / "data")
    assert "does not exist" in d["why"] and d["files"] == [] and d["auto_update"] is True
    assert os.listdir(work) == [] and os.listdir(home) == []


@needs_casa
def test_your_configuration_is_reported(tmp_path):
    home = tmp_path / "home"
    data = tmp_path / "data"
    (data / "geodetic").mkdir(parents=True)
    (home / ".casa").mkdir(parents=True)
    (home / ".casa" / "config.py").write_text(
        f"measurespath = {str(data)!r}\nmeasures_auto_update = False\ndata_auto_update = False\n")
    rep = probe(sys.executable, tmp_path, clean_env(home))
    d = rep["casa_data"]
    assert d["ready"] is True and d["measurespath"] == str(data) and d["auto_update"] is False
    assert d["files"] == [str(home / ".casa" / "config.py")]


HAS_CASACONFIG = importlib.util.find_spec("casaconfig") is not None


@pytest.mark.skipif(not HAS_CASACONFIG, reason="casaconfig")
def test_the_hook_gives_setups_copy_over_your_configuration(tmp_path):
    """Notes section 85, with the real casaconfig: casaconfig reads
    ~/.casa/config.py after any site configuration, so only the hook (run
    as the .pth runs it) can make a kernel use the environment's copy; the
    rest of your configuration stays, auto-updates go off."""
    home = tmp_path / "home"
    (home / ".casa").mkdir(parents=True)
    (home / ".casa" / "config.py").write_text(
        "measurespath = '/home/jo/mine'\nmeasures_auto_update = True\nlog2term = True\n")
    hook = tmp_path / "hook"
    hook.mkdir()
    (hook / C.HOOK_MODULE).write_text(C.HOOK_TEXT)
    d = tmp_path / "envdata"
    (d / "geodetic").mkdir(parents=True)
    code = (C.HOOK_PTH_TEXT.strip() + "\nfrom casaconfig import config as c\n"
            "print(c.measurespath, c.datapath, c.measures_auto_update, c.data_auto_update, c.log2term)")
    env = clean_env(home, PYTHONPATH=str(hook), CUBEVIS_CASA_DATA=str(d))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                         cwd=str(tmp_path)).stdout.split()
    assert out == [str(d), f"['{d}',", "'/home/jo/mine']", "False", "False", "True"]
    env.pop("CUBEVIS_CASA_DATA")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                         cwd=str(tmp_path)).stdout.split()
    assert out[0] == "/home/jo/mine" and out[-3] == "True"


def test_the_launcher_points_kernels_at_setups_copy():
    d = "/c/envs/x/" + C.DATA_DIR
    e = {"python": "/c/envs/x/bin/python", "prefix": "/c/envs/x", "kind": "conda",
         "marker": {"schema": 1, "casa_data": {"dir": d}},
         "casa_site_config": "/c/envs/x/" + C.SITE_CONFIG_FILE}      # an earlier casadata too
    text = L.text("k", {}, e, "/home/jo", "gui1")
    assert f"export {C.DATA_VAR}={d}" in text and "CASASITECONFIG" not in text
    assert text.index(C.DATA_VAR) < text.index("exec ")
    text = L.text("k", {"env": {C.DATA_VAR: ""}}, e, "/home/jo", "gui1")    # the kernel's wins
    assert text.count(C.DATA_VAR) == 1 and f"export {C.DATA_VAR}=''" in text


def test_the_launcher_sets_casasiteconfig_for_an_earlier_casadata_copy():
    e = {"python": "/c/envs/x/bin/python", "prefix": "/c/envs/x", "kind": "conda",
         "casa_site_config": "/c/envs/x/" + C.SITE_CONFIG_FILE}
    text = L.text("k", {}, e, "/home/jo", "gui1")
    assert f"export CASASITECONFIG=/c/envs/x/{C.SITE_CONFIG_FILE}" in text
    assert text.index("CASASITECONFIG") < text.index("exec ")
    # The kernel's own value wins: the launcher does not set it.
    text = L.text("k", {"env": {"CASASITECONFIG": "/site/mine.py"}}, e, "/home/jo", "gui1")
    assert text.count("CASASITECONFIG") == 1 and "export CASASITECONFIG=/site/mine.py" in text
    e.pop("casa_site_config")
    assert "CASASITECONFIG" not in L.text("k", {}, e, "/home/jo", "gui1")


# --------------------------------------------------------------------------
# The laptop side: refused before connecting
# --------------------------------------------------------------------------

@pytest.fixture
def recorded(tmp_path, monkeypatch):
    """Setup's state with kernels: *name* -> capabilities (None: never said)."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("CUBEVIS_HOST_ID", "gui1")

    def make(**kernels):
        st = S.load()
        st.add_network("n", login_host=None, user="jo")
        st.add_environment("e", network="n", python="/c/x/bin/python", kind="conda",
                           prefix="/c/x", hosts="all")
        for name, caps in kernels.items():
            k = st.add_kernel(name, environment="e")
            if caps is not None:
                k["capabilities"] = caps
                k["capability_errors"] = {a: "casatasks is not installed"
                                          for a, v in caps.items() if not v}
        S.save(st)
    return make


def test_require_refuses_only_what_setup_recorded(recorded):
    recorded(both={"visplot": True, "iclean": True}, plots={"visplot": True, "iclean": False},
             old=None)
    for name in ("both", "cubevis-both"):                       # setup's or Jupyter's name
        C.require(name, "iclean")
        C.require(name, "visplot")
    with pytest.raises(C.MissingCapability) as exc:
        C.require("cubevis-plots", "iclean")
    assert "cannot run interactive clean: casatasks is not installed" in str(exc.value)
    assert "python -m cubevis.setup HOST" in str(exc.value)
    C.require("plots", "visplot")
    C.require("old", "iclean")                                  # never checked: not refused
    C.require("somebody-elses", "iclean")                       # not setup's: not refused


def test_no_setup_state_refuses_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "none"))
    C.require("anything", "iclean")


def test_a_negative_record_is_tried_not_trusted(recorded, monkeypatch, caplog):
    """Darrell 2026-11-09: a kernel recorded without xarray-ms (checked before
    it was installed) refused every visplot test.  A record can be older than
    the environment, so the connection tries the kernel, with a warning."""
    pytest.importorskip("jupyter_client")
    import logging
    import jupyter_client
    made = []

    class Stop(Exception):
        pass

    def manager(kernel_name):
        made.append(kernel_name)
        raise Stop
    monkeypatch.setattr(jupyter_client, "AsyncKernelManager", manager)
    recorded(plots={"visplot": True, "iclean": False})
    from cubevis.imaging import RemoteImagingSession
    with caplog.at_level(logging.WARNING), pytest.raises(Stop):
        RemoteImagingSession({"vis": "x.ms", "imagename": "x"}, "python3")       # not setup's
    assert "recorded" not in caplog.text
    with caplog.at_level(logging.WARNING), pytest.raises((Stop, ValueError)):
        RemoteImagingSession({"vis": "x.ms", "imagename": "x"}, "cubevis-plots")
    assert "setup recorded that kernel 'cubevis-plots' cannot run iclean" in caplog.text


def _bare_connection(app="iclean", name="cubevis-plots"):
    from cubevis.remote import RemoteObjectConnection
    conn = RemoteObjectConnection.__new__(RemoteObjectConnection)
    conn._capability = (app, name)
    return conn


def test_a_module_the_worker_cannot_import_is_the_capability(recorded):
    """The object could not be made because the worker cannot import a module:
    ``MissingCapability`` with what to do, and the record follows."""
    recorded(plots={"visplot": True, "iclean": True})
    conn = _bare_connection()
    with pytest.raises(C.MissingCapability) as exc:
        conn._raise_if_missing({"error": "x", "traceback": "Traceback ...\n  File ...\n"
                                "ModuleNotFoundError: No module named 'casatasks'\n"})
    assert "cannot run interactive clean: ModuleNotFoundError: No module named 'casatasks'" \
        in str(exc.value) and 'pip install "cubevis[iclean]"' in str(exc.value)
    assert C.recorded("cubevis-plots", "iclean") is False
    assert "casatasks" in C.kernel_record("plots")["capability_errors"]["iclean"]
    # Any other failure is the application's own.
    conn._raise_if_missing({"error": "x", "traceback": "ValueError: bad\n"})
    # An import failure the application wrapped: the error says it.
    vis = _bare_connection(app="visplot")
    wrapped = ("xarray-ms failed to open 'x.ms': chunk manager 'dask' is not available. Please "
               "make sure 'dask' is installed and importable. <<class 'ImportError'>>")
    with pytest.raises(C.MissingCapability, match="cannot run visplot: xarray-ms failed to open"):
        vis._raise_if_missing({"error": wrapped, "traceback": "Traceback ...\nRuntimeError: " + wrapped})
    assert C.recorded("cubevis-plots", "visplot") is False
    # A connection that worked marks it again (a package installed since).
    C.mark("cubevis-plots", "iclean", True)
    assert C.recorded("cubevis-plots", "iclean") is True
    assert "iclean" not in C.kernel_record("plots")["capability_errors"]


def test_iclean_takes_a_setup_kernels_own_name(tmp_path, recorded, monkeypatch):
    """Setup prints ``kernel_name="NAME"``; Jupyter knows ``cubevis-NAME``.
    Every remote connection resolves it, as visplot always did (Darrell,
    2026-11-09: iclean failed with NoSuchKernel)."""
    pytest.importorskip("jupyter_client")
    import json as _json
    import jupyter_client
    monkeypatch.setenv("JUPYTER_DATA_DIR", str(tmp_path / "jd"))
    monkeypatch.setenv("JUPYTER_PATH", str(tmp_path / "jd"))
    d = tmp_path / "jd" / "kernels" / "cubevis-cvpost106-iclean"
    d.mkdir(parents=True)
    (d / "kernel.json").write_text(_json.dumps({"argv": ["python", "-c", "pass"],
                                                "display_name": "x", "language": "python"}))
    recorded(**{"cvpost106-iclean": {"visplot": True, "iclean": True},
                "plots": {"visplot": True, "iclean": False}})
    started = []

    class Stop(Exception):
        pass

    def manager(kernel_name):
        started.append(kernel_name)
        raise Stop
    monkeypatch.setattr(jupyter_client, "AsyncKernelManager", manager)
    from cubevis.imaging import RemoteImagingSession
    with pytest.raises(Stop):
        RemoteImagingSession({"vis": "x.ms", "imagename": "x"}, "cvpost106-iclean")
    assert started == ["cubevis-cvpost106-iclean"]
    with pytest.raises(ValueError, match="no Jupyter kernel named 'nope' here"):
        RemoteImagingSession({"vis": "x.ms", "imagename": "x"}, "nope")
    assert started == ["cubevis-cvpost106-iclean"]


def test_a_kernel_on_another_node_of_a_cluster_is_setups_kernel(recorded):
    """``python -m cubevis.setup jupyter NAME NODE`` makes ``cubevis-NAME-NODE``:
    the capability check knows it as NAME (before 5c it knew nothing of it, so
    never refused it)."""
    recorded(plots={"visplot": True, "iclean": False})
    st = S.load()
    st.add_node("cvpost107", network="n", hostname="cvpost107.example.org")
    S.save(st)
    from cubevis.setup.sessions import setup_kernel_name
    assert setup_kernel_name("cubevis-plots-cvpost107", S.load()) == "plots"
    assert setup_kernel_name("cubevis-plots-cvpost107") == "plots-cvpost107"   # no state: as before
    assert setup_kernel_name("cubevis-other-cvpost107", S.load()) == "other-cvpost107"
    with pytest.raises(C.MissingCapability):
        C.require("cubevis-plots-cvpost107", "iclean")
    C.require("cubevis-plots-cvpost107", "visplot")


def test_visplot_needs_its_whole_extra(tmp_path):
    """Darrell 2026-11-09: xarray-ms was there but dask was not, and every
    remote open failed ("chunk manager 'dask' is not available").  The probe
    checks every package of cubevis[xarray] (by distribution, nothing
    imported), and of cubevis[casa6] for interactive clean."""
    pytest.importorskip("xarray_ms")
    prelude = ("import importlib.metadata as _m\n"
               "_v = _m.version\n"
               "def _version(name):\n"
               "    if name in ('dask', 'distributed'):\n"
               "        raise _m.PackageNotFoundError(name)\n"
               "    return _v(name)\n"
               "_m.version = _version\n")
    r = subprocess.run([sys.executable, "-c", L.TEST_CODE], input=prelude + C.PROBE,
                       capture_output=True, text=True, cwd=str(tmp_path), timeout=120,
                       env=clean_env(tmp_path))
    rep = C.parse(r.stdout)
    assert rep is not None, r.stdout + r.stderr
    try:
        from importlib.metadata import requires
        has_meta = bool(requires("cubevis"))
    except Exception:
        has_meta = False
    if not has_meta:
        pytest.skip("cubevis has no installed metadata here")
    assert rep["capabilities"]["visplot"] is False
    assert rep["errors"]["visplot"] == "not installed: dask, distributed"
