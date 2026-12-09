"""The program setup sends to a node to make, check and remove its own
environments (``cubevis.setup.envmake``; design 7c, stage 2c step 3).

    pytest tests/manual/setup/test_envmake.py

No ssh: the program runs here under ``python3 -`` exactly as setup sends it,
with a fake ``conda`` (a shell script: ``create -y -p PREFIX ...`` makes a
venv with ``conda-meta``; ``env remove -y -p PREFIX`` removes it).  The
fake is steered by ``FAKE_CONDA_FAIL=create|remove`` in the environment of
the program (the detached worker inherits it).

Every test runs the node program under this Python and, when there is one,
under a real Python 3.6 (RHEL 8's python3; ``CUBEVIS_TEST_PY36`` or
``/opt/py36/bin/python3.6``), so the worker and the actions are checked on
the oldest interpreter a node may have.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

from cubevis.setup import envmake as E

FAKE_CONDA = r'''#!/bin/sh
case "$1 $2" in
  "create -y")
      [ "$FAKE_CONDA_FAIL" = locks ] && [ -z "$CONDA_PKGS_DIRS" ] && { mkdir -p "$4"
          echo "    OSError: [Errno 37] No locks available" >&2; echo "Upload did not complete." >&2; exit 1; }
      [ "$FAKE_CONDA_FAIL" = locks-always ] && { echo "    OSError: [Errno 37] No locks available" >&2; exit 1; }
      [ -n "$CONDA_PKGS_DIRS" ] && echo "pkgs=$CONDA_PKGS_DIRS" > "$FAKE_CONDA_SEEN"
      [ "$FAKE_CONDA_FAIL" = create ] && { mkdir -p "$4"; echo "fake conda: solver failed" >&2; exit 1; }
      "%(py)s" -m venv --without-pip "$4" && mkdir -p "$4/conda-meta" ;;
  "env remove")
      [ "$FAKE_CONDA_FAIL" = remove ] && { echo "fake conda: cannot remove" >&2; exit 1; }
      rm -rf "$5" ;;
  *) echo "fake conda: $*" >&2; exit 1;;
esac
'''


PY36 = os.environ.get("CUBEVIS_TEST_PY36") or "/opt/py36/bin/python3.6"
NODE_PYTHONS = [pytest.param(sys.executable, id="this-python"),
                pytest.param(PY36, id="python36", marks=pytest.mark.skipif(
                    not os.path.exists(PY36), reason="no Python 3.6 (CUBEVIS_TEST_PY36)"))]


@pytest.fixture(params=NODE_PYTHONS)
def node(tmp_path, request):
    node_python = request.param
    conda = tmp_path / "bin" / "conda"
    conda.parent.mkdir()
    conda.write_text(FAKE_CONDA % {"py": sys.executable})
    conda.chmod(0o755)
    cfg = tmp_path / "config"
    envs = tmp_path / "envs"
    envs.mkdir()

    class Node:
        tool, config_dir, envs_dir = str(conda), str(cfg), str(envs)
        tmp = tmp_path
        python = node_python

        def call(self, action, env=None, **req):
            req = dict(action=action, config_dir=self.config_dir, marker=E.MARKER_FILE, **req)
            r = subprocess.run([self.python, "-"], input=E.payload(req), stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, universal_newlines=True,
                               env=dict(os.environ, **(env or {})), timeout=60)
            lines = [l for l in r.stdout.splitlines() if l.startswith(E.ANSWER)]
            assert lines, (r.stdout, r.stderr)
            return json.loads(lines[-1][len(E.ANSWER):])

        def start(self, name="cubevis-1.0.97", env=None, **extra):
            req = dict(name=name, prefix=f"{self.envs_dir}/{name}", tool=self.tool, python="3.12",
                       spec=E.spec("1.0.97"), version="1.0.97", setup={"host": "gui1"})
            req.update(extra)
            return self.call("start", env=env, **req)

        def wait(self, name="cubevis-1.0.97", states=("ok", "failed", "died")):
            for _ in range(300):
                st = self.call("status", name=name)["status"]
                if st and st["state"] in states:
                    return st
                time.sleep(0.1)
            pytest.fail(f"still {st}")

    return Node()


def test_names_and_the_spec():
    assert E.base_name("1.0.97") == "cubevis-1.0.97"
    assert E.base_name("1.0.97.dev3+gabc") == "cubevis-1.0.97.dev3-gabc"
    assert E.candidate_names("1.0.97")[:3] == ["cubevis-1.0.97", "cubevis-1.0.97-2", "cubevis-1.0.97-3"]
    assert E.spec("1.0.97") == "cubevis[visplot]==1.0.97"
    assert E.pick_tool([{"name": "micromamba"}, {"name": "mamba"}, {"name": "conda"}])["name"] == "conda"
    assert E.pick_tool([{"name": "micromamba"}, {"name": "mamba"}])["name"] == "mamba"
    assert E.pick_tool([]) is None
    assert E.human_bytes(1536 * 1024 ** 2) == "1.5 GB" and E.human_bytes(None) == "unknown"


def test_plan_says_where_and_what_is_taken(node):
    (node.tmp / "envs" / "cubevis-1.0.97").mkdir()
    r = node.call("plan", dirs=[node.envs_dir, str(node.tmp / "new" / "deeper"), "/proc/nothing-here"],
                  names=E.candidate_names("1.0.97"))
    assert r["ok"] and r["jobs"] == {}
    a, b, c = r["dirs"]
    assert a["writable"] and a["exists"] and a["taken"] == ["cubevis-1.0.97"] and a["free"] > 0
    assert b["writable"] and not b["exists"] and b["taken"] == []      # would be made
    if os.geteuid() != 0:                    # root can write anywhere: nothing to see
        assert not c["writable"]


def test_the_default_install_is_pip_in_the_new_environment_and_no_marker_until_it_works(node):
    """No install override: the worker runs ``PREFIX/bin/python -m pip
    install SPEC``.  The fake's venv has no pip, so it fails -- which shows
    that the marker is written only after the install, and that the step
    reached is recorded."""
    r = node.start()
    assert r["ok"] and r["started"], r
    st = node.wait()
    assert st["state"] == "failed" and st["done"] == ["create"], st
    assert "pip install cubevis[visplot]==1.0.97 failed" in st["error"]
    assert not os.path.exists(f"{node.envs_dir}/cubevis-1.0.97/{E.MARKER_FILE}")
    log = open(st["log"]).read()
    assert f"$ {node.envs_dir}/cubevis-1.0.97/bin/python -m pip install cubevis[visplot]==1.0.97" in log
    assert f"$ {node.tool} create -y -p {node.envs_dir}/cubevis-1.0.97 python=3.12 pip" in log


def test_a_complete_environment_has_its_marker_and_is_listed(node):
    r = node.start(install_shell='echo installing into "$PREFIX"; touch "$PREFIX/installed"')
    assert r["ok"] and r["started"]
    st = node.wait()
    assert st["state"] == "ok", st
    prefix = f"{node.envs_dir}/cubevis-1.0.97"
    marker = json.load(open(f"{prefix}/{E.MARKER_FILE}"))
    assert marker["schema"] == 1 and marker["name"] == "cubevis-1.0.97" and marker["version"] == "1.0.97"
    assert marker["spec"] == "cubevis[visplot]==1.0.97" and marker["python"] == "3.12"
    assert marker["setup"] == {"host": "gui1"} and marker["tool"] == node.tool
    assert os.path.exists(f"{prefix}/installed") and os.path.isdir(f"{prefix}/conda-meta")
    from cubevis.setup import discover as D
    assert D.setup_marker(prefix)["name"] == "cubevis-1.0.97"         # what discovery reads
    r = node.call("plan", dirs=[node.envs_dir], names=E.candidate_names("1.0.97"))
    assert r["dirs"][0]["taken"] == ["cubevis-1.0.97"] and r["jobs"]["cubevis-1.0.97"]["state"] == "ok"


def test_the_worker_is_detached_from_the_connection(node):
    """The call returns at once, with the worker still running: nothing
    holds the connection's pipes (ssh would wait for them)."""
    t0 = time.time()
    r = node.start(install_shell="sleep 2")
    assert time.time() - t0 < 1.5, "the call waited for the worker"
    assert r["started"] and r["status"]["state"] in ("starting", "running")
    assert node.wait(states=("running",))["state"] == "running"
    assert node.wait()["state"] == "ok"


def test_a_second_start_while_running_does_not_start_another(node):
    node.start(install_shell="sleep 2")
    node.wait(states=("running",))
    r = node.start(install_shell="true")
    assert r["ok"] and r["started"] is False and r["status"]["state"] == "running"
    assert node.wait()["state"] == "ok"
    log = open(f"{node.config_dir}/make/cubevis-1.0.97.log").read()
    assert log.count("$ ") == 2                                  # one create, one install


def test_a_failed_create_leaves_a_partial_prefix_and_the_next_try_clears_it(node):
    node.start(env={"FAKE_CONDA_FAIL": "create"}, install_shell="true")
    st = node.wait()
    assert st["state"] == "failed" and "create failed" in st["error"] and st["done"] == []
    assert os.path.isdir(f"{node.envs_dir}/cubevis-1.0.97")             # the fake's leftover
    assert any("solver failed" in l for l in st["log_tail"])
    r = node.start(install_shell="true")                                # resumes: removes, makes again
    assert r["ok"] and r["started"]
    st = node.wait()
    assert st["state"] == "ok", st
    assert os.path.exists(f"{node.envs_dir}/cubevis-1.0.97/{E.MARKER_FILE}")


def test_a_failed_install_resumes_after_the_create_step(node):
    node.start(install_shell="exit 3")
    st = node.wait()
    assert st["state"] == "failed" and st["done"] == ["create"]
    node.start(install_shell="true")
    assert node.wait()["state"] == "ok"
    log = open(f"{node.config_dir}/make/cubevis-1.0.97.log").read()
    assert log.count("create -y -p") == 1                                # not made again
    assert log.count("$ exit 3") == 1 and log.count("$ true") == 1


def test_what_is_not_setups_is_never_touched(node):
    mine = node.tmp / "envs" / "cubevis-1.0.97"
    mine.mkdir()
    (mine / "precious").write_text("x")
    r = node.start(install_shell="true")
    assert not r["ok"] and "exists already" in r["error"]
    assert (mine / "precious").exists()
    r = node.call("remove", prefix=str(mine), tool=node.tool)
    assert not r["ok"] and "not made by cubevis setup" in r["error"]
    assert (mine / "precious").exists()
    (mine / E.MARKER_FILE).write_text(json.dumps({"schema": 1, "name": "other-name"}))
    r = node.call("remove", prefix=str(mine), tool=node.tool)
    assert not r["ok"] and "not named as its marker says" in r["error"]
    assert (mine / "precious").exists()


def test_bad_requests_are_refused(node):
    assert "absolute path" in node.start(prefix="relative/cubevis-1.0.97")["error"]
    assert "ending in the name" in node.start(prefix=f"{node.envs_dir}/other")["error"]
    assert "not an executable" in node.start(tool="/nonexistent/conda")["error"]
    if os.geteuid() != 0:
        assert "cannot write" in node.start(name="cubevis-9", prefix="/proc/x/cubevis-9")["error"]


def test_a_worker_that_is_gone_is_said_to_have_died(node):
    os.makedirs(f"{node.config_dir}/make")
    with open(f"{node.config_dir}/make/cubevis-1.0.97.json", "w") as f:
        json.dump({"state": "running", "step": "installing", "pid": 2 ** 22 + 12345,
                   "prefix": "/x"}, f)
    st = node.call("status", name="cubevis-1.0.97")["status"]
    assert st["state"] == "died" and "gone" in st["error"]
    assert node.call("status", name="cubevis-nothing")["status"] is None


def test_remove_uses_the_tools_own_remove_and_clears_the_job(node):
    node.start(install_shell="true")
    assert node.wait()["state"] == "ok"
    prefix = f"{node.envs_dir}/cubevis-1.0.97"
    r = node.call("remove", prefix=prefix, tool=node.tool, env={"FAKE_CONDA_FAIL": "remove"})
    assert not r["ok"] and not r["removed"] and "still there" in r["error"]
    assert any("cannot remove" in l for l in r["output"])
    assert os.path.exists(prefix)                                        # never rm'd by setup
    r = node.call("remove", prefix=prefix, tool=node.tool)
    assert r["ok"] and r["removed"] and not os.path.exists(prefix)
    assert node.call("status", name="cubevis-1.0.97")["status"] is None


def test_a_package_cache_that_cannot_lock_gets_a_scratch_one(node):
    """Lustre without flock: conda says "No locks available".  The create is
    tried again with a scratch package cache, which is removed afterwards."""
    seen = node.tmp / "seen"
    node.start(env={"FAKE_CONDA_FAIL": "locks", "FAKE_CONDA_SEEN": str(seen)}, install_shell="true")
    st = node.wait()
    assert st["state"] == "ok", st
    pkgs = seen.read_text().split("=", 1)[1].strip()
    assert "cubevis-pkgs-" in pkgs and not os.path.exists(pkgs)
    log = open(st["log"]).read()
    assert "package cache cannot be locked here" in log and log.count("create -y -p") == 2
    assert os.path.exists(f"{node.envs_dir}/cubevis-1.0.97/{E.MARKER_FILE}")


def test_a_failure_says_why_in_one_line(node):
    node.start(env={"FAKE_CONDA_FAIL": "locks-always"}, install_shell="true")
    st = node.wait()
    assert st["state"] == "failed"
    assert st["reason"] == "OSError: [Errno 37] No locks available", st
    node.start(install_shell="echo 'ERROR: no matching distribution' >&2; exit 1")
    st = node.wait()
    assert st["state"] == "failed" and st["reason"] == "ERROR: no matching distribution", st


@pytest.mark.skipif(not os.path.isdir("/proc/self"), reason="needs Linux /proc")
def test_status_of_a_running_job_says_what_it_is_doing(node):
    """Life signs from the system, not from the worker's say-so: the log, and
    the live processes under the worker (names, CPU, data moved)."""
    node.start(install_shell="sleep 3")
    st = node.wait(states=("running",))
    for _ in range(30):                      # the sleep starts a moment after "running"
        a = node.call("status", name="cubevis-1.0.97")["status"].get("activity") or {}
        if "sleep" in (a.get("procs") or []):
            break
        time.sleep(0.1)
    assert "sleep" in a["procs"], a
    assert a["alive"] >= 2 and a["cpu"] >= 0 and a["io"] > 0 and a["disk_wait"] == 0
    assert a["log_size"] > 0 and a["log_age"] >= 0
    assert node.wait()["state"] == "ok"
    assert "activity" not in node.call("status", name="cubevis-1.0.97")["status"]


# --------------------------------------------------------------------------
# add: interactive clean, CASA's data (iclean design step 5b)
# --------------------------------------------------------------------------

def test_the_specs_for_interactive_clean():
    assert E.spec("1.0.97", iclean=True) == "cubevis[visplot,iclean]==1.0.97"
    assert E.add_spec("1.0.97", iclean=True) == "cubevis[visplot,iclean]==1.0.97"
    assert E.add_spec("1.0.97") == ""                    # CASA's data alone: no pip
    job = E.casa_data_job("/c/envs/cubevis-1.0.97/")
    from cubevis.setup import capabilities as C
    assert job["dir"] == "/c/envs/cubevis-1.0.97/share/cubevis-casa-data"
    assert job["program"] == C.DATA_PROGRAM and set(job["hook"]) == {C.HOOK_MODULE, C.HOOK_PTH}


def _add(node, prefix, **extra):
    req = dict(prefix=prefix, spec=E.add_spec("1.0.97", iclean=True), version="1.0.97",
               setup={"host": "gui1"}, marker_update={"iclean": True})
    req.update(extra)
    return node.call("add", **req)


def test_add_installs_into_setups_own_and_says_so_in_its_marker(node):
    node.start(install_shell="true")
    assert node.wait()["state"] == "ok"
    prefix = f"{node.envs_dir}/cubevis-1.0.97"
    r = _add(node, prefix, install_shell='echo "$PREFIX" > "$PREFIX/added"')
    assert r["ok"] and r["started"], r
    st = node.wait()
    assert st["state"] == "ok" and st["done"] == ["create", "install"], st
    assert open(f"{prefix}/added").read().strip() == prefix
    marker = json.load(open(f"{prefix}/{E.MARKER_FILE}"))
    assert marker["name"] == "cubevis-1.0.97" and marker["spec"] == "cubevis[visplot]==1.0.97"
    assert marker["iclean"] is True and marker["created"]
    assert [a["spec"] for a in marker["added"]] == ["cubevis[visplot,iclean]==1.0.97"]
    log = open(f"{node.config_dir}/make/cubevis-1.0.97.log").read()
    assert log.count("create -y -p") == 1                       # not made again


FAKE_CASACONFIG = {
    "__init__.py": '''
import os
def pull_data(path=None, version=None, force=False, logger=None, verbose=None):
    if os.environ.get("FAKE_PULL_FAIL"):
        raise RuntimeError("cannot reach go.nrao.edu")
    os.makedirs(os.path.join(path, "geodetic"), exist_ok=True)
    with open(os.path.join(path, "readme.txt"), "w") as f:
        f.write(os.environ.get("FAKE_RUNDATA", "casarundata-2026.12.1-001.tar.gz"))
def measures_available():
    return ["WSRT_Measures_20261208-160001.ztar", "WSRT_Measures_20261209-160001.ztar"]
def measures_update(path=None, version=None, **kw):
    with open(os.path.join(path, "geodetic", "readme.txt"), "w") as f:
        f.write(version)
def get_data_info(path=None, logger=None, type=None):
    def read(p):
        return open(p).read() if os.path.exists(p) else None
    r, m = read(os.path.join(path, "readme.txt")), read(os.path.join(path, "geodetic", "readme.txt"))
    return {"casarundata": r and {"version": r, "date": "2026-12-01"},
            "measures": m and {"version": m, "date": "2026-12-09"}}
''',
    "config.py": '''
measurespath = "/home/jo/.casa/data"
datapath = ["/home/jo/.casa/data"]
measures_auto_update = True
data_auto_update = True
'''}


def _site_packages(prefix):
    import glob
    return glob.glob(f"{prefix}/lib/python3*/site-packages")[0]


def _fake_casaconfig(prefix):
    d = os.path.join(_site_packages(prefix), "casaconfig")
    os.makedirs(d)
    for name, text in FAKE_CASACONFIG.items():
        with open(os.path.join(d, name), "w") as f:
            f.write(text)


def test_add_downloads_casa_data_with_casaconfig_and_points_kernels_there(node):
    """Notes section 85: the environment's own casaconfig downloads the
    newest data (no casadata package, no pip); the hook it gets then makes
    casaconfig's configuration use it -- in a real interpreter, through the
    .pth -- whatever the user's configuration says, with auto-updates off."""
    from cubevis.setup import capabilities as C
    node.start(install_shell="true")
    node.wait()
    prefix = f"{node.envs_dir}/cubevis-1.0.97"
    _fake_casaconfig(prefix)
    job = E.casa_data_job(prefix)
    r = _add(node, prefix, spec=E.add_spec("1.0.97"), casa_data=job, marker_update={})
    assert r["ok"], r
    st = node.wait()
    assert st["state"] == "ok" and st["done"] == ["create", "casa-data"], st   # no pip
    log = open(st["log"]).read()
    assert "pip install" not in log.split("---- ")[-1]
    want = {"casarundata": {"version": "casarundata-2026.12.1-001.tar.gz", "date": "2026-12-01"},
            "measures": {"version": "WSRT_Measures_20261209-160001.ztar", "date": "2026-12-09"}}
    data = json.load(open(f"{prefix}/{E.MARKER_FILE}"))["casa_data"]
    assert data["dir"] == job["dir"] and data["versions"] == want and data["at"]
    assert C.describe_versions(want) == "casarundata 2026.12.1-001, measures 20261209-160001"
    site = _site_packages(prefix)
    assert open(f"{site}/{C.HOOK_PTH}").read() == C.HOOK_PTH_TEXT
    code = ("from casaconfig import config as c; "
            "print(c.measurespath, c.datapath, c.measures_auto_update, c.data_auto_update)")
    run = lambda **env: subprocess.run([f"{prefix}/bin/python", "-c", code], universal_newlines=True,
                                       stdout=subprocess.PIPE, env=dict(os.environ, **env)).stdout.split(None, 1)
    assert run() == ["/home/jo/.casa/data", "['/home/jo/.casa/data'] True True\n"]
    assert run(CUBEVIS_CASA_DATA=job["dir"]) == [
        job["dir"], f"['{job['dir']}', '/home/jo/.casa/data'] False False\n"]
    assert run(CUBEVIS_CASA_DATA="")[0] == "/home/jo/.casa/data"     # off for one kernel
    # update-data: the same job again on an environment that has it
    r = _add(node, prefix, spec="", casa_data=job, marker_update={}, update=True,
             casa_data_shell=None)
    st = node.wait()
    assert st["state"] == "ok", st
    marker = json.load(open(f"{prefix}/{E.MARKER_FILE}"))
    assert marker["casa_data"]["versions"] == want and len(marker["updated"]) == 1


def test_casa_data_that_cannot_be_downloaded_leaves_no_hook(node):
    from cubevis.setup import capabilities as C
    node.start(install_shell="true")
    node.wait()
    prefix = f"{node.envs_dir}/cubevis-1.0.97"
    _fake_casaconfig(prefix)
    r = node.call("add", env={"FAKE_PULL_FAIL": "1"}, prefix=prefix, spec="", version="1.0.97",
                  setup={}, marker_update={}, casa_data=E.casa_data_job(prefix))
    assert r["ok"], r
    st = node.wait()
    assert st["state"] == "failed" and "cannot reach go.nrao.edu" in (st.get("reason") or ""), st
    assert not os.path.exists(f"{_site_packages(prefix)}/{C.HOOK_PTH}")
    assert "casa_data" not in json.load(open(f"{prefix}/{E.MARKER_FILE}"))


def test_the_default_add_is_pip_with_each_requirement(node):
    node.start(install_shell="true")
    node.wait()
    prefix = f"{node.envs_dir}/cubevis-1.0.97"
    _add(node, prefix, spec=E.add_spec("1.0.97", True))
    st = node.wait()
    assert st["state"] == "failed" and st["done"] == ["create"]      # the fake has no pip
    log = open(st["log"]).read()
    assert f"$ {prefix}/bin/python -m pip install cubevis[visplot,iclean]==1.0.97" in log
    assert "iclean" not in json.load(open(f"{prefix}/{E.MARKER_FILE}"))     # marker: last
    _add(node, prefix, spec=E.add_spec("1.0.97", True), install_shell="true")
    assert node.wait()["state"] == "ok"


def test_add_never_touches_an_environment_that_is_not_setups(node):
    mine = node.tmp / "envs" / "mine"
    (mine / "bin").mkdir(parents=True)
    r = _add(node, str(mine), install_shell="touch \"$PREFIX/touched\"")
    assert not r["ok"] and "not made by cubevis setup" in r["error"]
    assert not (mine / "touched").exists()


# ---------------------------------------------------------------------- #
# --devel: the development environment, its wheel, updates in place      #
# ---------------------------------------------------------------------- #

def test_the_development_environment_names_and_pip_runs():
    assert E.devel_names("datolite")[:2] == ["cubevis-devel-datolite", "cubevis-devel-datolite-2"]
    assert E.devel_names("my mac")[0] == "cubevis-devel-my-mac"
    assert E.wheel_spec("/w/cubevis-1.1.9-py3-none-any.whl") == "/w/cubevis-1.1.9-py3-none-any.whl[visplot]"
    assert E.wheel_spec("/w/c.whl", iclean=True) == "/w/c.whl[visplot,iclean]"
    # From PyPI: one upgrade; from a wheel: with dependencies, then the
    # wheel alone again, forced (a rebuilt checkout keeps its version).
    assert E.update_pip("1.1.9") == [["cubevis[visplot]==1.1.9"]]
    assert E.update_pip("1.1.9", wheel="/w/c.whl") == [["/w/c.whl[visplot]"],
                                                      ["--no-deps", "--force-reinstall", "/w/c.whl"]]


def _put(node, data=b"PK wheel bytes", **extra):
    import base64
    import hashlib
    req = dict(dir="cubevis-devel-gui1", file="cubevis-1.1.9-py3-none-any.whl",
               sha256=hashlib.sha256(data).hexdigest(), data=base64.b64encode(data).decode())
    req.update(extra)
    return node.call("put", **req)


def test_put_writes_one_wheel_per_environment_and_checks_it(node):
    r = _put(node)
    assert r["ok"], r
    path = r["path"]
    assert path == f"{node.config_dir}/wheels/cubevis-devel-gui1/cubevis-1.1.9-py3-none-any.whl"
    assert open(path, "rb").read() == b"PK wheel bytes" and r["size"] == 14
    # Another wheel replaces it (the directory holds the latest only).
    r = _put(node, b"newer", file="cubevis-1.1.10.dev1-py3-none-any.whl")
    assert r["ok"] and os.listdir(os.path.dirname(path)) == ["cubevis-1.1.10.dev1-py3-none-any.whl"]
    # Damaged on the way, or a name that leaves the directory: refused.
    r = _put(node, sha256="0" * 64)
    assert not r["ok"] and "damaged" in r["error"]
    assert not _put(node, dir="..")["ok"] and not _put(node, file="../x.whl")["ok"]


def test_the_wheel_install_runs_each_pip_in_turn(node):
    """``pip`` (a list of runs) replaces the one ``pip install SPEC``; a run
    that fails stops the rest (the fake's venv has no pip: the first fails)."""
    r = node.start(name="cubevis-devel-gui1", prefix=f"{node.envs_dir}/cubevis-devel-gui1",
                   spec="/w/c.whl[visplot]", pip=[["/w/c.whl[visplot]"], ["--no-deps", "/w/c.whl"]],
                   marker_update={"devel": True, "source": "devel"})
    assert r["ok"], r
    st = node.wait("cubevis-devel-gui1")
    assert st["state"] == "failed" and st["done"] == ["create"]
    log = open(st["log"]).read()
    assert "-m pip install /w/c.whl[visplot]\n" in log and "--no-deps" not in log


def test_an_update_in_place_rewrites_the_marker_and_says_so(node):
    name, prefix = "cubevis-devel-gui1", f"{node.envs_dir}/cubevis-devel-gui1"
    node.start(name=name, prefix=prefix, spec="/w/a.whl[visplot]", version="1.1.9.dev1",
               install_shell="true", marker_update={"devel": True, "source": "devel"})
    assert node.wait(name)["state"] == "ok"
    m = json.load(open(f"{prefix}/{E.MARKER_FILE}"))
    assert m["devel"] is True and m["version"] == "1.1.9.dev1" and "updated" not in m
    r = node.call("add", prefix=prefix, update=True, spec="/w/b.whl[visplot]", version="1.1.9.dev2",
                  pip=E.update_pip("1.1.9.dev2", wheel="/w/b.whl"), setup={"host": "gui1"},
                  marker_update={"version": "1.1.9.dev2", "spec": "/w/b.whl[visplot]"},
                  install_shell='echo updated > "$PREFIX/updated"')
    assert r["ok"] and r["started"], r
    st = node.wait(name)
    assert st["state"] == "ok", st
    m = json.load(open(f"{prefix}/{E.MARKER_FILE}"))
    assert m["version"] == "1.1.9.dev2" and m["spec"] == "/w/b.whl[visplot]" and m["devel"] is True
    assert [u["spec"] for u in m["updated"]] == ["/w/b.whl[visplot]"] and "added" not in m
    assert open(f"{prefix}/updated").read().strip() == "updated"
    assert open(st["log"]).read().count("create -y -p") == 1          # not made again
