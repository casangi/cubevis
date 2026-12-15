"""``python -m cubevis.setup`` (remote session design, stage 2; ``setup
HOST``: design 7c).

    pytest tests/manual/setup/test_cli.py
    CUBEVIS_SSH_RIG=1 CUBEVIS_TEST_KERNEL_PYTHON=/path/to/python \\
        pytest tests/manual/setup/test_cli.py           # + the rig

The rig: ``sudo devel/tools/ssh_rig.sh`` (a disposable container or VM only):
a password login host, and a password node under two names
(``compute``, ``compute2``: one sshd), as the user alice.  The tests that
log in as alice give her, on the "node", a fake ``~/miniforge3/bin/conda``
listing ``envs/hrs`` (a venv with ``conda-meta`` that sees
``CUBEVIS_TEST_KERNEL_PYTHON``'s packages: the same cubevis as here),
``envs/plain`` (no cubevis) and ``envs/alt`` (a copy of cubevis whose
kernel-side code differs).  The fake conda also makes (``create -y -p``) and
removes (``env remove -y -p``) environments, and fails to make one while
``~/fail-conda-create`` exists; the tests of setup's own environments
(``CUBEVIS_SETUP_TEST_INSTALL`` replaces the pip install by one that points
the new environment at this checkout) clean up after themselves.

Without the rig: status, refusals, the earlier layout's files being left
alone, unattended runs never looping.  With it, ``setup HOST`` driven
through a real terminal (pexpect) as a user would answer it, then
``check`` and ``status``; a host reached directly, a second kernel, a
rerun; environments refused and the mismatch override; a cluster and a
second node of it; two computers sharing one configuration directory; a
csh login shell; a real kernel started through the launcher.

Each test plays the computer ``CUBEVIS_HOST_ID=gui1`` (``gui2`` too, where
two are needed), with its sockets in the test's own directory.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

import pytest

from cubevis.setup import sshgen as G
from cubevis.setup import state as S

needs_rig = pytest.mark.skipif(os.environ.get("CUBEVIS_SSH_RIG") != "1",
                               reason="set CUBEVIS_SSH_RIG=1 with the ssh test rig running (devel/tools/ssh_rig.sh)")
needs_ssh = pytest.mark.skipif(not shutil.which("ssh") or not shutil.which("perl"),
                               reason="needs ssh and perl")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
KERNEL_PY = os.environ.get("CUBEVIS_TEST_KERNEL_PYTHON")
needs_kernel_py = pytest.mark.skipif(not KERNEL_PY, reason="set CUBEVIS_TEST_KERNEL_PYTHON")

HOST = "compute.example.test:2202"
LOGIN = ["--answer", "via_login=y", "--answer", "login_host=login.example.test:2201",
         "--answer", "login_user=alice", "--answer", "user=alice"]
DIRECT = ["--answer", "via_login=n", "--answer", "user=alice"]
STORE = ["--answer", "store=command", "--answer", "store_command=echo 's3cret pw!'"]


@pytest.fixture
def home(monkeypatch):
    d = tempfile.mkdtemp(prefix="cvc", dir="/tmp")         # short: ControlPath sockets
    monkeypatch.setenv("XDG_CONFIG_HOME", d)
    monkeypatch.setenv("CUBEVIS_HOST_ID", "gui1")
    monkeypatch.setenv("CUBEVIS_RUNTIME_DIR", f"{d}/run")
    monkeypatch.setenv("CUBEVIS_SETUP_KNOWN_HOSTS", f"{d}/known_hosts")   # not ~/.ssh
    monkeypatch.setenv("JUPYTER_DATA_DIR", f"{d}/jupyter")         # Jupyter kernels: not ~
    yield d
    for host in ("gui1", "gui2"):
        cfg = os.path.join(d, "cubevis", "hosts", host, "ssh", "config")
        if os.path.exists(cfg):
            env = dict(os.environ, CUBEVIS_RUNTIME_DIR=f"{d}/run" if host == "gui1"
                       else f"{d}/run-{host}")
            aliases = [l.split()[1] for l in open(cfg) if l.startswith("Host ") and "*" not in l]
            for a in aliases:
                subprocess.run(["ssh", "-F", cfg, "-O", "exit", a], capture_output=True, env=env)
    shutil.rmtree(d, ignore_errors=True)


def _env(home, **extra):
    env = dict(os.environ, XDG_CONFIG_HOME=home, NO_COLOR="1",
               PYTHONPATH=os.pathsep.join([ROOT] + [p for p in sys.path if p]))
    env.pop("SSH_WRAPPER_RULES", None)
    env.pop("SSH_WRAPPER_DEBUG", None)       # its log is in the real ~/.ssh
    env.pop("CUBEVIS_ALLOW_MISMATCH", None)
    env["CUBEVIS_SETUP_ALLOW_PLAIN_COMMAND"] = "1"      # the rig's password: echo
    env.setdefault("CUBEVIS_SETUP_USER_SSH_CONFIG", "/dev/null")   # not this machine's
    env.update(extra)
    return env


def _run(home, *args, input=None, timeout=300, host=None, cwd=None, **extra):
    # Another computer: its own name and its own local disk for sockets (on
    # one machine, it would otherwise ride on the first one's connections).
    # *cwd*: python -m puts it first on sys.path (default: here, the checkout).
    if host:
        extra.update(CUBEVIS_HOST_ID=host, CUBEVIS_RUNTIME_DIR=f"{home}/run-{host}")
    return subprocess.run([sys.executable, "-m", "cubevis.setup", *args], capture_output=True,
                          text=True, env=_env(home, **extra), timeout=timeout, cwd=cwd,
                          input=input if input is not None else "")


def _flat(r):
    return " ".join(r.stdout.split())             # messages are wrapped


def test_help_and_empty_status(home):
    r = _run(home, "--help")
    assert r.returncode == 0 and "network" in r.stdout and "check" in r.stdout
    assert "HOST" in r.stdout
    r = _run(home, "status")
    assert r.returncode == 0 and "nothing set up yet" in r.stdout
    assert not os.path.exists(os.path.join(home, "cubevis", "state.json"))


def test_import_is_light():
    """The ssh "inside" test runs at every connection: no visplot, no bokeh;
    setup itself imports none of them either."""
    code = ("import sys, cubevis.setup.inside, cubevis.setup.__main__; "
            "print(any(m.startswith(('bokeh', 'cubevis.toolbox', 'dask')) for m in sys.modules))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env=dict(os.environ, PYTHONPATH=ROOT))
    assert r.stdout.strip() == "False", r.stderr


def test_unknown_network_bad_state_and_arguments(home):
    r = _run(home, "network", "nope")
    assert r.returncode == 1 and "no network 'nope'" in r.stdout
    r = _run(home, "--kernel", "k", "status")
    assert r.returncode == 2 and "--kernel goes with a host" in r.stderr
    r = _run(home, "--yes", "bad host!")
    assert r.returncode == 1 and "does not look like one" in r.stdout
    os.makedirs(os.path.join(home, "cubevis"), exist_ok=True)
    with open(os.path.join(home, "cubevis", "state.json"), "w") as f:
        f.write("{broken")
    r = _run(home, "status")
    assert r.returncode == 1 and "cannot be read" in r.stdout


@needs_ssh
def test_unattended_failure_skips_and_old_layout_is_left_alone(home):
    """--yes on a host that cannot be reached: the step fails once and is
    skipped (no retry loop); nothing about the host is kept (stage 2c step 4:
    the login is tested before anything is saved).  The earlier
    layout's ssh/config (here the bash setup's) is mentioned, not touched:
    another computer sharing the directory may still use it."""
    sshd = os.path.join(home, "cubevis", "ssh")
    os.makedirs(sshd)
    old = "# Written by cubevis-setup from ~/.config/cubevis/hosts/*.conf\nHost old\n"
    with open(os.path.join(sshd, "config"), "w") as f:
        f.write(old)
    r = _run(home, "--yes", "--answer", "via_login=n", "--answer", "user=jo",
             "nosuch.example.invalid", timeout=120)
    out = _flat(r)
    assert "not used any more" in out and "cubevis/ssh/config" in out
    assert open(os.path.join(sshd, "config")).read() == old
    assert "FAIL" in out and "cannot find" in out
    assert r.returncode == 1
    st = S.load()
    assert not st.nodes() and not st.networks()
    assert "added network: example (direct, domain example.invalid)" in out   # named from the domain
    assert "forgot: node nosuch, network example (the login did not work)" in out
    assert "Nothing about nosuch.example.invalid was kept" in out
    assert "example-nosuch" not in open(G.config_path()).read()
    assert str(G.config_path()).endswith("cubevis/hosts/gui1/ssh/config")
    # The answers are kept as a draft (this computer's file only), offered next time.
    assert "your answers were" in out
    assert "nosuch.example.invalid" in (S.load().local.get("drafts") or {})
    r = _run(home, "--yes", "--answer", "use_draft=n", "--answer", "via_login=n", "--answer", "user=jo",
             "nosuch.example.invalid", timeout=120)
    out = _flat(r)
    assert "nothing was kept but the answers: directly, user jo on nosuch.example.invalid" in out
    assert "Use those answers again? [Y/n] n" in out
    assert "Do you log in to an intermediate host before" in out             # asked again
    assert r.returncode == 1 and not S.load().networks()


def test_bad_names_are_refused(home):
    r = _run(home, "--yes", "--answer", "via_login=y", "--answer", "login_host=gw.example.org",
             "--answer", "login_user=j o", "node1.example.org", timeout=60)
    assert r.returncode == 1 and "user name 'j o'" in r.stdout
    assert not S.load().networks()


# ---------------------------------------------------------------------- #
# The rig: alice's environments on the "node"                              #
# ---------------------------------------------------------------------- #

def _alice_ok():
    import pwd
    try:
        pwd.getpwnam("alice")
    except KeyError:
        return False
    return os.geteuid() == 0


needs_alice = pytest.mark.skipif(not _alice_ok(), reason="needs root and the rig's user alice")


def _as_alice(cmd, timeout=300):
    return subprocess.run(["su", "-", "alice", "-c", cmd], capture_output=True, text=True,
                          timeout=timeout)


ALICE_ENVS = r'''
set -e
rm -rf ~/miniforge3 ~/.config/cubevis && mkdir -p ~/miniforge3/bin ~/miniforge3/envs ~/visplot-data
python3 -m venv --without-pip ~/miniforge3/envs/plain
cat > ~/miniforge3/bin/conda <<'C'
#!/bin/sh
case "$*" in
  "env list --json") printf '{"envs": ["%s/miniforge3"' "$HOME"
                     for e in "$HOME"/miniforge3/envs/*; do printf ', "%s"' "$e"; done; echo ']}';;
  "config --show envs_dirs --json") printf '{"envs_dirs": ["%s/miniforge3/envs"]}\n' "$HOME";;
  "create -y -p "*) shift 3; prefix=$1
      if [ -e "$HOME/fail-conda-create" ]; then
          mkdir -p "$prefix"; echo "fake conda: solver failed" >&2; exit 1
      fi
      @PY@ -m venv --without-pip "$prefix" && mkdir -p "$prefix/conda-meta";;
  "env remove -y -p "*) shift 4; rm -rf "$1";;
  *) echo "fake conda: $*" >&2; exit 1;;
esac
C
chmod +x ~/miniforge3/bin/conda
sed -i "s|@PY@|${KPY:-python3}|" ~/miniforge3/bin/conda
if [ -n "$KPY" ]; then
  KSITE=$("$KPY" -c "import sysconfig; print(sysconfig.get_paths()['purelib'])")
  for e in hrs alt; do
    "$KPY" -m venv --without-pip ~/miniforge3/envs/$e
    mkdir -p ~/miniforge3/envs/$e/conda-meta
    SITE=$(~/miniforge3/envs/$e/bin/python -c "import sysconfig; print(sysconfig.get_paths()['purelib'])")
    cp -r "$KSITE"/cubevis-*.dist-info "$SITE"/
    if [ $e = hrs ]; then src="$ROOT"; else
      src=~/alt-src; rm -rf $src; mkdir -p $src; cp -r "$ROOT/cubevis" $src/
      echo "ALT_CHANGE = 1" >> $src/cubevis/remote/worker_main.py
    fi
    printf '%s\n%s\n' "$src" "$KSITE" > "$SITE/kernel.pth"
    rm -f "$SITE/cubevis.pth"
  done
fi
'''


@pytest.fixture(scope="module")
def alice_envs():
    if not _alice_ok():
        pytest.skip("needs root and the rig's user alice")
    r = _as_alice(f"KPY={shlex.quote(KERNEL_PY or '')} ROOT={shlex.quote(ROOT)} "
                  f"bash -c {shlex.quote(ALICE_ENVS)}")
    assert r.returncode == 0, r.stderr
    return "/home/alice/miniforge3/envs"


def _host(home, *answers, host=HOST, kernel=None, route=LOGIN, who=None, **extra):
    args = ["--yes", *route, *STORE, "--answer", "inside=127.0.0.0/8", *answers, host]
    if kernel:
        args += ["--kernel", kernel]
    return _run(home, *args, host=who, **extra)


# ---------------------------------------------------------------------- #
# The rig, through a real terminal                                         #
# ---------------------------------------------------------------------- #

def _spawn(home, *args):
    pexpect = pytest.importorskip("pexpect")
    return pexpect.spawn(sys.executable, ["-m", "cubevis.setup", *args], env=_env(home),
                         encoding="utf-8", timeout=120, dimensions=(50, 200))


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_interactive_host(home, alice_envs):
    import pexpect
    p = _spawn(home, HOST)
    script = [
        (r"Go ahead\?", ""),                                         # the wrapper
        # The rig's node answers directly from here (it asks for a password):
        # a login host is still asked for -- off site -- with no as the default.
        (r"this computer reaches compute.example.test directly", None),
        (r"through an intermediate host\? \[y/N\]", "y"),
        (r"The intermediate host's name", "login.example.test:2201"),
        (r"Your user name on login.example.test", "alice"),
        (r"Your user name on compute.example.test", ""),             # alice (default)
        (r"Store your password for alice@login.example.test that way", "y"),
        (r"Which store\?", "command"),
        (r"Command", "echo 's3cret pw!'"),
        (r"Name for the stored entry", ""),
        (r"Press Enter when it is stored", ""),
        (r"Store your password for alice@compute.example.test that way", "y"),
        (r"same password as for login host example-login\?", "y"),
        (r"cluster's nodes\? \[y/N\]", ""),
        (r"\[u\]se these, \[c\]hange them", "c"),
        (r"Ranges \(CIDR", "127.0.0.0/8"),
        (r"Environment \[1\]", ""),
        (r"Working directory \[~\]", "~/visplot-data"),
        (r"Variables \('none' for none\)", "OMP_NUM_THREADS=2"),
        (r"A name for the kernel .*\[visplot-data\]", "tw-hya"),   # default: the directory
    ]
    for pat, ans in script:
        p.expect(pat)
        if ans is not None:
            p.sendline(ans)
    p.expect(r"Changed in this run")
    p.expect(pexpect.EOF)
    out = " ".join(p.before.split())
    p.close()
    assert p.exitstatus == 0, out
    st = S.load()
    net = st.networks()["example"]
    assert net["login"]["password"] and net["password"] and net["inside"] == ["127.0.0.0/8"]
    assert st.nodes()["compute"]["status"] == "ok" and st.nodes()["compute"]["standalone"]
    k = st.section("kernels")["tw-hya"]
    assert k["status"] == "ok" and k["workdir"] == "/home/alice/visplot-data"
    assert k["env"] == {"OMP_NUM_THREADS": "2"}
    assert k["launcher"] == "/home/alice/.config/cubevis/launch/gui1/tw-hya.sh"
    e = st.section("environments")[k["environment"]]
    assert e["python"] == f"{alice_envs}/hrs/bin/python" and e["hosts"] == ["compute"]
    from cubevis._fingerprint import fingerprint
    assert e["fingerprint"] == k["fingerprint"] == fingerprint()
    r = _run(home, "check")
    assert r.returncode == 0 and "all checks passed" in r.stdout, r.stdout
    assert "kernel tw-hya on compute: starts in /home/alice/visplot-data" in _flat(r)
    r = _run(home, "status")
    assert "this computer is inside: direct" in r.stdout
    assert "kernel tw-hya: environment ~/miniforge3/envs/hrs, starts in ~/visplot-data" in r.stdout


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_direct_host_a_second_kernel_and_a_rerun(home, alice_envs):
    """No login host; then --kernel adds a kernel without the environment
    questions; a rerun checks both (and changes nothing)."""
    r = _host(home, "--answer", "workdir=~", "--answer", "env_vars=none", route=DIRECT)
    assert r.returncode == 0, r.stdout
    assert "Inside ranges" not in r.stdout                   # no login host: nothing to decide
    text = open(G.config_path()).read()
    assert "ProxyJump" not in text and "Host example-compute" in text
    r = _host(home, "--answer", "kernel=", "--answer", "workdir=~/visplot-data",
              "--answer", "env_vars=A=1", kernel="hrs-imaging", route=DIRECT)
    assert r.returncode == 0, r.stdout
    assert "The Python environment for kernels" not in r.stdout
    st = S.load()
    assert sorted(st.section("kernels")) == ["compute", "hrs-imaging"]
    assert st.section("kernels")["compute"]["environment"] == \
        st.section("kernels")["hrs-imaging"]["environment"]
    r = _run(home, "--yes", HOST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "kernel compute: starts in ~" in out and "kernel hrs-imaging: starts in ~/visplot-data" in out
    assert "Changed in this run" not in r.stdout


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_environments_refused_and_the_mismatch_override(home, alice_envs):
    """Listed with the reason: alt's kernel-side code differs.  Chosen, it
    is refused; with CUBEVIS_ALLOW_MISMATCH=1 it is used, and said so.  A
    path without cubevis is refused too."""
    r = _host(home, "--answer", "environment=~/miniforge3/envs/plain", route=DIRECT)
    out = _flat(r)
    assert r.returncode == 1 and "cubevis is not installed in it" in out, r.stdout
    assert "its kernel-side code differs" in out and "same kernel-side code as here" in out
    rows = [l for l in r.stdout.splitlines() if "miniforge3/envs/" in l]
    assert "envs/hrs" in rows[0]                             # usable first
    alt_n = [l.split(".")[0].split()[-1] for l in rows if "envs/alt" in l][0]
    r = _host(home, "--answer", f"environment={alt_n}", route=DIRECT)
    assert r.returncode == 1 and "cannot be used" in _flat(r)
    assert not S.load().section("kernels")
    r = _host(home, "--answer", f"environment={alt_n}", "--answer", "workdir=~",
              "--answer", "env_vars=none", route=DIRECT, CUBEVIS_ALLOW_MISMATCH="1")
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "used anyway: CUBEVIS_ALLOW_MISMATCH is set" in out
    k = S.load().section("kernels")["compute"]
    assert k["status"] == "ok" and S.load().section("environments")[k["environment"]]["prefix"] \
        .endswith("/envs/alt")
    r = _run(home, "check")                                   # without the override: flagged
    assert r.returncode == 1 and "its kernel-side code differs" in _flat(r)
    assert S.load().section("kernels")["compute"]["status"] == "flagged"
    # setup HOST then offers another environment (Darrell 2026-11-03, after
    # a kernel-side change here): the default, the first usable (hrs).
    r = _host(home, route=DIRECT)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "has other kernel-side code than this computer's cubevis" in out
    assert "kernel environment: compute:" in out and "other kernel-side code)" in out
    st = S.load()
    k = st.section("kernels")["compute"]
    assert k["status"] == "ok" and st.section("environments")[k["environment"]]["prefix"] \
        .endswith("/envs/hrs")
    assert any(e["prefix"].endswith("/envs/alt") for e in st.section("environments").values())


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_a_cluster_and_another_of_its_nodes(home, alice_envs):
    """compute is set up as a node of cluster 'comp' (compute*); its first
    kernel's settings become the cluster's defaults; compute2 then joins it
    without a question about the route, finds the cluster's kernel there, and
    a second kernel made from it starts from those defaults."""
    r = _host(home, "--answer", "cluster=y", "--answer", "cluster_name=comp",
              "--answer", "cluster_pattern=compute*", "--answer", "kernel=tw-hya",
              "--answer", "workdir=~/visplot-data", "--answer", "env_vars=A=1")
    assert r.returncode == 0, r.stdout
    st = S.load()
    assert st.section("clusters") == {"comp": {"network": "example", "pattern": "compute*",
                                               "workdir": "/home/alice/visplot-data",
                                               "env": {"A": "1"}}}
    e = st.section("environments")[st.section("kernels")["tw-hya"]["environment"]]
    assert e["cluster"] == "comp" and e["hosts"] == []
    r = _run(home, "--yes", "compute2.example.test:2202")
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "added node: compute2 to cluster comp" in out
    assert "intermediate host" not in out and "cluster's nodes?" not in out
    assert "kernel tw-hya: starts in ~/visplot-data" in out
    st = S.load()
    assert st.nodes()["compute2"]["cluster"] == "comp" and st.nodes()["compute2"]["status"] == "ok"
    assert st.section("kernels")["tw-hya"]["checked_on"] == "compute2"
    status = _run(home, "status").stdout
    assert "cluster comp: nodes compute* (set up: compute, compute2)" in status
    assert "new kernels start from: directory ~/visplot-data, sets A" in status
    rules = open(G.rules_path()).read()
    assert "*.example.test" in rules
    # A second kernel, nothing answered: the cluster's defaults.
    r = _run(home, "--yes", "compute2.example.test:2202", "--kernel", "imaging")
    assert r.returncode == 0, r.stdout
    assert "Cluster comp's defaults are offered" in _flat(r)
    k = S.load().section("kernels")["imaging"]
    assert k["workdir"] == "/home/alice/visplot-data" and k["env"] == {"A": "1"}


@needs_rig
@needs_ssh
def test_rig_two_computers_share_one_directory(home, alice_envs):
    """gui1 sets up a host; gui2, sharing the directory, sees it, chooses
    its own password store, and gets its own ssh files and wrapper; gui1's
    stay as they were.  Then each checks, and state.json holds one
    network."""
    r = _host(home, "--answer", "environment=none", route=DIRECT)  # logins only: no kernel
    gui1 = os.path.join(home, "cubevis", "hosts", "gui1")
    cfg1 = open(os.path.join(gui1, "ssh", "config")).read()
    rules1 = open(os.path.join(gui1, "ssh", "rules")).read()
    assert "backend=command" in rules1, r.stdout

    r = _run(home, "status", host="gui2")
    assert "computer   gui2" in r.stdout and "network example" in r.stdout
    r = _run(home, "--yes", *STORE, "--answer", "environment=none", HOST, host="gui2")
    out = _flat(r)
    assert "no password store chosen yet" in out
    assert "Log in to the node compute" in out and "ok Log in to the node compute" in out, r.stdout
    gui2 = os.path.join(home, "cubevis", "hosts", "gui2")
    assert os.path.exists(os.path.join(gui2, "bin", "ssh"))
    assert "Host example-compute" in open(os.path.join(gui2, "ssh", "config")).read()
    assert "backend=command" in open(os.path.join(gui2, "ssh", "rules")).read()
    assert open(os.path.join(gui1, "ssh", "config")).read() == cfg1
    assert open(os.path.join(gui1, "ssh", "rules")).read() == rules1

    for host in (None, "gui2"):                       # None: gui1, the fixture's
        r = _run(home, "check", host=host)
        assert r.returncode == 0 and "all checks passed" in r.stdout, (host, r.stdout)
    shared = json.load(open(os.path.join(home, "cubevis", "state.json")))
    assert list(shared["networks"]) == ["example"] and "local" not in shared
    for host in ("gui1", "gui2"):
        loc = json.load(open(os.path.join(home, "cubevis", "hosts", host, "local.json")))
        assert loc["local"]["store"] == "command"


@needs_rig
@needs_ssh
def test_rig_socket_directory_cleaned_away(home, alice_envs):
    """/tmp emptied (a reboot, a tmp cleaner) while setup is not running: the
    wrapper makes the socket directory again, closed to others, at the next
    login that needs a password."""
    _host(home, "--answer", "environment=none", route=DIRECT)
    assert S.load().nodes()["compute"]["status"] == "ok"
    subprocess.run(["ssh", "-F", str(G.config_path()), "-O", "exit", "example-compute"],
                   capture_output=True)
    shutil.rmtree(os.path.join(home, "run"))
    r = _run(home, "check")
    assert r.returncode == 0 and "all checks passed" in r.stdout, r.stdout
    import stat
    for d in ("run", "run/cm"):
        assert stat.S_IMODE(os.stat(os.path.join(home, d)).st_mode) == 0o700


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_a_csh_login_shell(home, alice_envs):
    """Some accounts log in to tcsh: discovery, the launcher's installation
    and its test run go through it unchanged."""
    if not shutil.which("tcsh"):
        pytest.skip("needs tcsh")
    subprocess.run(["chsh", "-s", shutil.which("tcsh"), "alice"], check=True)
    try:
        r = _host(home, "--answer", "workdir=~", "--answer", "env_vars=X='a b'", route=DIRECT)
        assert r.returncode == 0, r.stdout
        assert "kernel compute on compute: starts in ~" in _flat(r)
        assert _run(home, "check").returncode == 0
    finally:
        subprocess.run(["chsh", "-s", "/bin/bash", "alice"], check=True)


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_a_kernel_runs_through_the_launcher(home, alice_envs):
    """The design's claim (7b, 7c 4a): sshpyk takes the kernel's launcher as
    remote_python, so the kernel starts in its working directory with its
    variables -- here next to the test MS, opened by a relative path when
    it is there."""
    r = _host(home, "--answer", "kernel=tw-hya", "--answer", "workdir=~/visplot-data",
              "--answer", "env_vars=CUBEVIS_TRY=node", route=DIRECT)
    assert r.returncode == 0, r.stdout
    lp = S.load().section("kernels")["tw-hya"]["launcher"]
    os.makedirs(os.path.expanduser("~/.local/share/jupyter/runtime"), exist_ok=True)
    code = f'''
import asyncio, sys
from jupyter_client.kernelspec import KernelSpec, KernelSpecManager
from jupyter_client.manager import AsyncKernelManager
class Specs(KernelSpecManager):
    def get_kernel_spec(self, name):
        return KernelSpec(argv=[sys.executable, "-c", "pass"], display_name="t", language="python",
            metadata={{"kernel_provisioner": {{"provisioner_name": "sshpyk-provisioner", "config": {{
                "ssh": {str(G.wrapper_path())!r}, "ssh_config": {str(G.config_path())!r},
                "ssh_host_alias": "example-compute", "remote_python": {lp!r},
                "remote_kernel_name": "python3", "launch_timeout": 90}}}}}})
CODE = """import os
ms = 'sis14_twhya_calibrated_flagged.ms'
n = None
if os.path.isdir(ms):
    import xarray_ms, xarray as xr
    n = len(xr.open_datatree(ms, engine='xarray-ms:msv2').children)
print(os.getcwd(), os.environ.get('CUBEVIS_TRY'), n)"""
async def main():
    km = AsyncKernelManager(kernel_name="not-on-disk", kernel_spec_manager=Specs())
    await km.start_kernel()
    kc = km.client(); kc.start_channels(); await kc.wait_for_ready(timeout=60)
    mid = kc.execute(CODE)
    while True:
        m = await kc.get_iopub_msg(timeout=120)
        if m["parent_header"].get("msg_id") != mid:
            continue
        if m["msg_type"] == "stream" and m["content"].get("name") == "stdout":
            print("KERNEL:", m["content"]["text"].strip()); break
        if m["msg_type"] == "error":
            print("KERNEL-ERROR:", m["content"]["evalue"]); break
    kc.stop_channels(); await km.shutdown_kernel(now=True)
asyncio.run(main())
'''
    kenv_vars = {k: v for k, v in _env(home).items() if k != "PYTHONPATH"}   # its own Python
    r = subprocess.run([KERNEL_PY, "-c", code], capture_output=True, text=True, timeout=300,
                       env=kenv_vars, cwd="/tmp")
    assert "KERNEL: /home/alice/visplot-data node" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
    if os.path.isdir("/home/alice/visplot-data/sis14_twhya_calibrated_flagged.ms"):
        n = r.stdout.split("KERNEL: /home/alice/visplot-data node")[1].split()[0]
        assert n.isdigit() and int(n) > 0, r.stdout


@needs_rig
@needs_ssh
def test_rig_inside_here_records_only_after_a_direct_connection(home, alice_envs):
    r = _run(home, "--yes", *LOGIN, *STORE, "--answer", "inside=none", "--answer", "environment=none",
             HOST)
    assert S.load().networks()["example"]["inside"] == [], r.stdout
    r = _run(home, "--yes", "network", "example", "--inside-here")
    assert r.returncode == 0 and "answers directly from here" in r.stdout, r.stdout
    assert S.load().networks()["example"]["inside"] == ["127.0.0.1/32"]
    assert "inside 127.0.0.1/32 -- this computer is inside: direct" in _run(home, "status").stdout
    # A node that does not answer directly: nothing recorded.
    st = S.load()
    st.add_node("far", network="example", hostname="compute.example.test", port=2299)
    st.networks()["example"]["inside"] = []
    st.networks()["example"]["default_node"] = "far"
    S.save(st)
    G.write(S.load())
    r = _run(home, "--yes", "network", "example", "--inside-here")
    out = _flat(r)
    assert r.returncode == 1 and "no direct connection from here" in out, r.stdout
    assert "Nothing recorded" in out and S.load().networks()["example"]["inside"] == []


@needs_rig
@needs_ssh
def test_rig_the_route_comes_from_the_users_ssh_configuration(home, alice_envs):
    """Stage 2c step 4: a user whose ~/.ssh/config has the node under a short
    name, behind a ProxyJump, with a login option of its own.  Setup asks
    nothing about the route, logs in through the generated file -- which
    carries the option -- and keeps the user's names for the next run."""
    cfg = os.path.join(home, "user_ssh_config")
    with open(cfg, "w") as f:
        f.write("Host gate\n    HostName login.example.test\n    Port 2201\n    User alice\n"
                "Host compute\n    HostName compute.example.test\n    Port 2202\n    User alice\n"
                "    ProxyJump gate\n    PreferredAuthentications password,keyboard-interactive\n"
                f"Host *\n    UserKnownHostsFile {home}/known_hosts\n")
    r = _run(home, "--yes", *STORE, "--answer", "inside=none", "--answer", "environment=none",
             "compute", CUBEVIS_SETUP_USER_SSH_CONFIG=cfg)
    out = _flat(r)
    assert "Your ssh configuration reaches compute (compute.example.test) through gate; setup " \
           "does the same: alice@login.example.test:2201 is the login host" in out, r.stdout
    # First contact: the host keys are recorded in setup's file, and shown.
    assert "first contact with login.example.test from setup's configuration: its host key " \
           "was recorded (" in out and "SHA256:" in out
    assert "intermediate host" not in out and "Your user name" not in out
    st = S.load()
    net = st.networks()["example"]
    assert net["login"]["ssh_name"] == "gate" and st.nodes()["compute"]["ssh_name"] == "compute"
    assert st.nodes()["compute"]["status"] == "ok", r.stdout
    text = open(G.config_path()).read()
    assert "    # from your ssh configuration (ssh -G compute, recorded " in text
    assert "    PreferredAuthentications password,keyboard-interactive\n" in text
    # The user's known-hosts file follows setup's own (here the tests' --
    # the same file, so once), in both blocks.
    assert text.count(f"    UserKnownHostsFile {home}/known_hosts\n") == 2
    assert text.count("    StrictHostKeyChecking accept-new\n") == 2
    assert text.count("    BatchMode yes\n") == 2
    # The user's file changes: reported, not followed; setup HOST asks.
    with open(cfg, "w") as f:
        f.write("Host gate\n    HostName login.example.test\n    Port 2201\n    User alice\n"
                "Host compute\n    HostName compute.example.test\n    Port 2202\n    User alice\n"
                "    ProxyJump gate\n    PreferredAuthentications keyboard-interactive,password\n"
                f"Host *\n    UserKnownHostsFile {home}/known_hosts\n")
    r = _run(home, "status", CUBEVIS_SETUP_USER_SSH_CONFIG=cfg)
    out = _flat(r)
    assert "your ssh configuration changed since setup recorded it" in out
    assert ("node compute (ssh -G compute): now PreferredAuthentications keyboard-interactive,password; "
            "no longer PreferredAuthentications password,keyboard-interactive") in out, r.stdout
    assert "PreferredAuthentications password,keyboard-interactive" in open(G.config_path()).read()
    r = _run(home, "diagnose", "compute", CUBEVIS_SETUP_USER_SSH_CONFIG=cfg)
    assert "PROBLEM: changed since: now PreferredAuthentications keyboard-interactive" in _flat(r)
    assert "this is a bug" not in _flat(r)
    r = _run(home, "--yes", *STORE, "--answer", "environment=none", "compute",
             CUBEVIS_SETUP_USER_SSH_CONFIG=cfg)
    out = _flat(r)
    assert "Your ssh configuration changed" in out and "Use your ssh configuration as it is now" in out
    assert "adopted ssh options: node compute" in out
    assert "PreferredAuthentications keyboard-interactive,password" in open(G.config_path()).read()
    assert "your ssh configuration changed" not in _flat(_run(home, "status", CUBEVIS_SETUP_USER_SSH_CONFIG=cfg))


@needs_rig
@needs_ssh
def test_rig_a_login_that_fails_keeps_nothing(home):
    """The login is tested before anything is kept (design 7c): a login host
    that does not answer leaves no network and no node behind."""
    r = _run(home, "--yes", "--answer", "via_login=y", "--answer",
             "login_host=login.example.test:2299", "--answer", "login_user=alice",
             "--answer", "user=alice", *STORE, HOST)
    out = _flat(r)
    assert r.returncode == 1, r.stdout
    assert "Nothing about compute.example.test was kept, since logging in did not work" in out
    st = S.load()
    assert not st.networks() and not st.nodes(), r.stdout
    assert "forgot: node compute, network example" in out
    # The next run offers the answers (Enter: yes) instead of asking them again.
    r = _run(home, "--yes", *STORE, HOST)
    out = _flat(r)
    assert r.returncode == 1, r.stdout
    assert ("nothing was kept but the answers: through alice@login.example.test (port 2299), "
            "user alice on compute.example.test") in out
    assert "Use those answers again? [Y/n]" in out
    assert "intermediate host" not in out                                    # not asked again
    assert "added network: example (through alice@login.example.test (port 2299); the answers of" in out
    assert not S.load().networks()


@needs_rig
@needs_ssh
def test_rig_a_login_host_with_a_second_factor(home, alice_envs):
    """``--2fa`` (design 7c, "Two-factor"): no password is stored for the
    login host.  Without a terminal, setup (and the wrapper, for kernels)
    stops and names the command; typed in a terminal, that command logs in
    once, and setup and the node's own stored-password login ride on it.
    (The rig's password prompt stands in for the second factor: what matters
    is that only the user can answer it.)"""
    pexpect = pytest.importorskip("pexpect")
    r = _run(home, "--yes", *LOGIN, *STORE, "--2fa", "--answer", "environment=none", HOST)
    out = _flat(r)
    assert r.returncode == 1, r.stdout
    assert "login.example.test asks for a second factor (a code, a push), so setup stores no " \
           "password for it" in out
    assert "There is no terminal here to log in with" in out
    st = S.load()                                  # kept: the user logs in next
    assert st.networks()["example"]["login"]["twofactor"] is True
    rules = open(G.rules_path()).read()
    assert "login.example.test  twofactor=yes" in rules and "service=" not in rules.split(
        "twofactor=yes")[0].splitlines()[-1]
    assert "login asks for a second factor" in _run(home, "status").stdout
    wrapper, cfg = str(G.wrapper_path()), str(G.config_path())
    cmd = f"{wrapper} -F {cfg} example-login true"
    assert cmd in out
    # A kernel (no terminal) going to the node: the wrapper names the command.
    k = subprocess.run([wrapper, "-F", cfg, "-o", "BatchMode=yes", "example-compute", "true"],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, env=_env(home))
    assert k.returncode == 255
    assert "asks for a second factor, and there is no shared connection to it now" in k.stderr
    assert cmd in k.stderr
    ex = subprocess.run([wrapper, "--explain", "-F", cfg, "example-login"], capture_output=True,
                        text=True, env=_env(home))
    assert "second factor: you log in (in a terminal); no stored password" in ex.stdout
    # The user runs the command in a terminal and answers the prompt.
    p = pexpect.spawn(wrapper, ["-F", cfg, "example-login", "true"], env=_env(home),
                      encoding="utf-8", timeout=60)
    p.expect("asks for a second factor: log in")
    p.expect("password:")
    p.sendline("s3cret pw!")
    p.expect(pexpect.EOF)
    p.close()
    assert p.exitstatus == 0, p.before
    # Now setup goes on, over that connection; the node logs in with its
    # stored password through it.
    r = _run(home, "--yes", *STORE, "--answer", "inside=none", "--answer", "environment=none",
             HOST)
    out = _flat(r)
    assert "over the shared connection (second factor)" in out, r.stdout
    assert S.load().nodes()["compute"]["status"] == "ok", r.stdout
    # --no-2fa takes it back: a stored password rule again.
    r = _run(home, "--yes", *STORE, "--no-2fa", "--answer", "inside=none",
             "--answer", "environment=none", HOST)
    assert "twofactor" not in open(G.rules_path()).read(), r.stdout
    assert "second factor: the login host login.example.test does not ask for one" in _flat(r) \
        or "does not ask for one" in _flat(r)


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_diagnose(home, alice_envs):
    """``setup diagnose HOST``: what setup knows, the two configurations side
    by side, the route, the wrapper's view, a login each way, the kernel-side
    code there -- and the problems each shows when something is wrong.
    Nothing it does changes what setup keeps."""
    cfg = os.path.join(home, "user_ssh_config")
    base = (f"Host compute\n    HostName compute.example.test\n    Port 2202\n    User alice\n"
            f"Host *\n    UserKnownHostsFile {home}/known_hosts\n")
    with open(cfg, "w") as f:
        f.write(base)
    r = _run(home, "--yes", *STORE, "--answer", "via_login=n", "--answer", "workdir=~",
             "--answer", "env_vars=none", "compute", CUBEVIS_SETUP_USER_SSH_CONFIG=cfg)
    assert r.returncode == 0, r.stdout
    state_before = open(S.state_path()).read()
    config_before = open(G.config_path()).read()
    r = _run(home, "diagnose", "compute", CUBEVIS_SETUP_USER_SSH_CONFIG=cfg)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    for part in ("1. What setup knows", "node compute of network example",
                 "2. Your ssh configuration and setup's",
                 "your ssh (ssh -G compute): alice@compute.example.test:2202, directly",
                 "setup recorded yours on",
                 "4. The wrapper", "password: stored", "ok: setup's (the wrapper and its "
                 "configuration, as kernels do): logged in", "6. The kernel-side code",
                 "kernels compute", "kernel-side code identical"):
        assert part in out, (part, r.stdout)
    assert "PROBLEM" not in out, r.stdout
    assert "3. The route" not in out                     # no login host: nothing to decide
    # The user's configuration gains a login option after setup ran.
    with open(cfg, "w") as f:
        f.write(base.replace("User alice\n", "User alice\n    PubkeyAuthentication no\n"))
    r = _run(home, "diagnose", "compute", CUBEVIS_SETUP_USER_SSH_CONFIG=cfg)
    out = _flat(r)
    assert "PROBLEM: changed since: now PubkeyAuthentication " in out, r.stdout   # no / false
    assert "python -m cubevis.setup compute asks to take it over" in out
    assert "this is a bug" not in out
    # Read-only: the state and the generated file are as they were.
    assert open(S.state_path()).read() == state_before
    assert open(G.config_path()).read() == config_before
    # A login that fails: the end of ssh's verbose output.
    st = S.load()
    st.nodes()["compute"]["port"] = 2299
    S.save(st)
    G.write(S.load())
    r = _run(home, "diagnose", "compute", CUBEVIS_SETUP_USER_SSH_CONFIG=cfg)
    out = _flat(r)
    assert r.returncode == 1, r.stdout
    assert "PROBLEM: setup's (the wrapper and its configuration, as kernels do)" in out
    assert "the end of ssh -v" in out and "6. The kernel-side code" not in out, r.stdout
    assert "differs: port is 2202 in yours, 2299 in setup's" in out
    # A host setup does not know.
    r = _run(home, "diagnose", "elsewhere.example.test")
    out = _flat(r)
    assert "setup does not know elsewhere.example.test" in out and r.returncode == 1, r.stdout


@needs_rig
@needs_ssh
def test_rig_found_ranges_are_the_default_answer(home, alice_envs):
    """Users rarely know their site's numbers: what setup finds (the node's
    own subnets) is offered and taken by default -- nothing to type."""
    r = _run(home, "--yes", *LOGIN, *STORE, "--answer", "environment=none", HOST)
    from cubevis.setup.steps import node_ranges
    st = S.load()
    want = node_ranges(st, "example")             # the rig's: loopback, so no /16 guess
    out = _flat(r)
    if want:
        assert "Found, from compute:" in out and "[u]se these" in out, r.stdout
        assert st.networks()["example"]["inside"] == S.collapse_ranges(want)
    else:
        assert "Nothing found to recognise the site by" in out, r.stdout
    assert "Give the site's address ranges" not in out


def test_jupyter_refuses_what_it_cannot_make(home):
    r = _run(home, "jupyter", "nope")
    assert r.returncode == 1 and "no kernel 'nope'" in r.stdout
    st = S.load()
    st.add_network("n", login_host=None, user="jo")
    st.add_node("a", network="n", hostname="a.example.org")
    st.add_environment("e", network="n", python="/e/bin/python", hosts=["a"])
    st.add_kernel("k", environment="e")
    S.save(st)
    r = _run(home, "jupyter", "k")
    assert r.returncode == 1 and "has no launcher yet" in _flat(r)
    r = _run(home, "jupyter", "k", "elsewhere")
    assert r.returncode == 1 and "not a node setup knows" in _flat(r)


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_jupyter_kernel_and_a_remote_plotter(home, alice_envs):
    """setup HOST makes the Jupyter kernel for the kernel it sets up and
    prints the visplot call; the setup kernel's own name works as
    kernel_name; `setup jupyter KERNEL NODE` adds another node of the
    cluster alongside; status lists them.  Then the printed call, the MS by
    its name in the kernel's working directory, run headless (field Ceres:
    the whole MS's first scatter needs more memory than a small test
    machine has)."""
    r = _host(home, "--answer", "cluster=y", "--answer", "cluster_name=comp",
              "--answer", "cluster_pattern=compute*", "--answer", "kernel=tw-hya",
              "--answer", "workdir=~/visplot-data", "--answer", "env_vars=none", route=LOGIN)
    assert r.returncode == 0, r.stdout
    assert 'kernel_name="tw-hya"' in r.stdout and "visplot can use kernel tw-hya" in _flat(r)
    jd = os.path.join(home, "jupyter")
    spec = json.load(open(os.path.join(jd, "kernels", "cubevis-tw-hya", "kernel.json")))
    cfg = spec["metadata"]["kernel_provisioner"]["config"]
    assert cfg["ssh_host_alias"] == "example-compute" and cfg["ssh"] == str(G.wrapper_path())
    assert cfg["remote_python"] == "/home/alice/.config/cubevis/launch/gui1/tw-hya.sh"
    # setup jupyter for the same: already right, nothing written again.
    r = _run(home, "jupyter", "tw-hya")
    assert r.returncode == 0 and "jupyter kernel:" not in r.stdout, r.stdout
    # Another node of the cluster, alongside: its own Jupyter kernel, the
    # node added on the way (with the port the cluster's nodes share).
    r = _run(home, "jupyter", "tw-hya", "compute2")
    assert r.returncode == 0 and 'kernel_name="cubevis-tw-hya-compute2"' in r.stdout, r.stdout
    two = json.load(open(os.path.join(jd, "kernels", "cubevis-tw-hya-compute2", "kernel.json")))
    assert two["metadata"]["kernel_provisioner"]["config"]["ssh_host_alias"] == "example-compute2"
    assert S.load().nodes()["compute2"]["port"] == 2202
    r = _run(home, "status")
    assert 'kernel_name="tw-hya")   runs it on compute' in r.stdout, r.stdout
    assert 'kernel_name="cubevis-tw-hya-compute2")   runs it on compute2' in r.stdout
    if not os.path.isdir("/home/alice/visplot-data/sis14_twhya_calibrated_flagged.ms"):
        pytest.skip("the test MS is not in alice's ~/visplot-data")
    code = ("from cubevis.toolbox.visplot import VisibilityPlotter\n"
            "vp = VisibilityPlotter(ms='sis14_twhya_calibrated_flagged.ms', field='Ceres', "
            "backend='remote', kernel_name='tw-hya', headless=True)\n"
            "print('PLOTTER', type(vp._reader).__name__)\n")
    env = {k: v for k, v in _env(home).items() if k != "PYTHONPATH"}
    r = subprocess.run([KERNEL_PY, "-c", code], capture_output=True, text=True, timeout=600,
                       env=env, cwd="/tmp")
    assert "PLOTTER RemoteReductionContext" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_visplot_asks_the_kernel_for_its_fingerprint(home, alice_envs):
    """What visplot checks when it starts a remote kernel (2026-11-01): the
    kernel's fingerprint, computed in the kernel with this computer's code
    (``RemoteReductionContext.kernel_fingerprint``), through setup's Jupyter
    kernel -- sshpyk, the wrapper, the launcher.  No measurement set needed:
    only the kernel is started."""
    r = _host(home, "--answer", "kernel=fp", "--answer", "workdir=~",
              "--answer", "env_vars=none", route=DIRECT)
    assert r.returncode == 0, r.stdout
    code = ("from cubevis.toolbox.visplot.remote_reduction_context import RemoteReductionContext\n"
            "from cubevis.remote import SyncBridge\n"
            "from jupyter_client import AsyncKernelManager\n"
            "from cubevis import _fingerprint\n"
            "c = RemoteReductionContext.__new__(RemoteReductionContext)\n"
            "c._bridge = SyncBridge(name='fp-test'); c._bridge.start()\n"
            "c._km = AsyncKernelManager(kernel_name='cubevis-fp')\n"
            "c._bridge.run(c._km.start_kernel(), timeout=180)\n"
            "try:\n"
            "    print('THERE', c.kernel_fingerprint()); print('HERE', _fingerprint.fingerprint())\n"
            "finally:\n"
            "    c._bridge.run(c._km.shutdown_kernel(now=True), timeout=60)\n")
    env = {k: v for k, v in _env(home).items() if k != "PYTHONPATH"}
    r = subprocess.run([KERNEL_PY, "-c", code], capture_output=True, text=True, timeout=400,
                       env=env, cwd="/tmp")
    got = dict(l.split(" ", 1) for l in r.stdout.splitlines() if l.startswith(("THERE ", "HERE ")))
    assert got.get("THERE") and got.get("THERE") == got.get("HERE"), r.stdout[-2000:] + r.stderr[-3000:]


# ---------------------------------------------------------------------- #
# Setup's own environments (stage 2c step 3), over the rig                  #
# ---------------------------------------------------------------------- #

ENVS = "/home/alice/miniforge3/envs"


def _install_hook(then="", before=""):
    """What stands in for the pip install on the rig: point the new
    environment at this checkout and the kernel venv's packages, as
    ``alice_envs`` does for ``hrs`` (the release is not on PyPI).  *before*
    (a slow install: cubevis does not import until pip is done, so the
    environment is not usable yet) or *then* (after) run around it."""
    ksite = subprocess.run([KERNEL_PY, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
                           capture_output=True, text=True).stdout.strip()
    return ((f"{before} && " if before else "") +
            'SITE=$("$PREFIX/bin/python" -c "import sysconfig; print(sysconfig.get_paths()[\'purelib\'])")'
            f' && cp -r {shlex.quote(ksite)}/cubevis-*.dist-info "$SITE"/'
            f' && printf "%s\\n%s\\n" {shlex.quote(ROOT)} {shlex.quote(ksite)} > "$SITE/kernel.pth"'
            + (f" && {then}" if then else ""))


FAST = {"CUBEVIS_SETUP_POLL_SECONDS": "0.2"}


@pytest.fixture
def alice_tidy(alice_envs):
    """The tests below make environments on alice's side; the others expect
    ``hrs`` to be the only usable one."""
    def tidy():
        # A worker left by an aborted test must not outlive its job files ('[m]': pkill -f
        # would otherwise match this very command line).
        _as_alice("pkill -f '[m]ake/cubevis-.*[.]job[.]json'; sleep 0.3; "
                  "rm -rf ~/miniforge3/envs/cubevis-* ~/.config/cubevis/make ~/fail-conda-create; "
                  "[ -d ~/hrs.off ] && mv ~/hrs.off ~/miniforge3/envs/hrs; true")
    tidy()
    yield
    tidy()


def _made(prefix_glob="cubevis-*"):
    r = _as_alice(f"ls -d {ENVS}/{prefix_glob} 2>/dev/null")
    return sorted(r.stdout.split())


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_setup_makes_its_own_environment_when_asked(home, alice_tidy):
    """'new' at the environment question, with a usable one there: made in
    the background on the node, polled, checked, recorded (with its marker),
    and used by the kernel.  --cleanup lists it as in use and removes nothing."""
    r = _host(home, "--answer", "environment=new", "--answer", "make_env=y", "--answer", "workdir=~",
              "--answer", "env_vars=none", route=DIRECT,
              CUBEVIS_SETUP_TEST_INSTALL=_install_hook(then="sleep 1"), **FAST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "Making an environment for cubevis" in out and "You asked for one of setup's own" in out
    assert "installing cubevis (pip) ..." in out               # a poll saw it at work
    assert "is made" in out and "started environment" in out
    st = S.load()
    k = st.section("kernels")["compute"]
    e = st.section("environments")[k["environment"]]
    made = _made()
    assert len(made) == 1 and e["prefix"] == made[0] and "/envs/cubevis-" in e["prefix"]
    assert e["marker"]["schema"] == 1 and e["marker"]["setup"]["host"] == "gui1"
    assert k["status"] == "ok"
    from cubevis._fingerprint import fingerprint
    assert e["fingerprint"] == k["fingerprint"] == fingerprint()
    r2 = _as_alice(f"ls {made[0]} && ls ~/.config/cubevis/make")
    assert "cubevis-setup.json" in r2.stdout and ".log" in r2.stdout and ".json" in r2.stdout
    assert "made by setup, cubevis" in _run(home, "status").stdout
    # It is used by the kernel: --cleanup says so and keeps it.
    r = _run(home, "--yes", "--answer", "remove=1", "--cleanup", HOST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "used by kernel compute" in out and "not removed" in out and "Nothing removed" in out
    assert _made() == made
    # The next run finds it (made by setup, same code) and just checks the kernel.
    r = _run(home, "--yes", HOST)
    assert r.returncode == 0 and "Making an environment" not in r.stdout, r.stdout


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_none_usable_is_made_without_asking_and_older_ones_are_offered_for_removal(home, alice_tidy):
    """No usable environment (hrs set aside, out of conda's list): setup makes one (the default
    answer).  An older one of setup's own, made from this computer, that
    nothing uses is offered for removal afterwards; alt (the user's own,
    unusable too) is never offered."""
    _as_alice("mv ~/miniforge3/envs/hrs ~/hrs.off && "          # out of conda's list
              "cp -a ~/miniforge3/envs/alt ~/miniforge3/envs/cubevis-0.0.1 && "
              "printf '{\"schema\":1,\"name\":\"cubevis-0.0.1\",\"version\":\"0.0.1\","
              "\"setup\":{\"host\":\"gui1\"}}' > ~/miniforge3/envs/cubevis-0.0.1/cubevis-setup.json")
    r = _host(home, "--answer", "workdir=~", "--answer", "env_vars=none", "--answer", "cleanup=y",
              route=DIRECT, CUBEVIS_SETUP_TEST_INSTALL=_install_hook(), **FAST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "No environment on compute has the same kernel-side code" in out
    assert "Older environments setup made on compute" in out
    assert "removed ~/miniforge3/envs/cubevis-0.0.1" in out and "removed environment" in out
    made = _made()
    assert len(made) == 1 and "cubevis-0.0.1" not in made[0]
    assert os.path.isdir(f"{ENVS}/alt")                                  # the user's own: untouched
    st = S.load()
    assert st.section("kernels")["compute"]["status"] == "ok"
    assert st.section("environments")[st.section("kernels")["compute"]["environment"]]["prefix"] == made[0]


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_cleanup_removes_what_is_chosen_and_only_setups_own(home, alice_tidy):
    """--cleanup HOST: setup's environments by their markers, from any
    computer, with what uses them and which computer made them; the default
    is the unused and superseded ones; a user's environment is never
    listed."""
    r = _host(home, "--answer", "workdir=~", "--answer", "env_vars=none", route=DIRECT)
    assert r.returncode == 0, r.stdout                                     # hrs: a kernel exists
    for n, host in (("0.0.1", "gui1"), ("0.0.2", "gui2")):
        _as_alice(f"cp -a ~/miniforge3/envs/alt ~/miniforge3/envs/cubevis-{n} && "
                  f"printf '{{\"schema\":1,\"name\":\"cubevis-{n}\",\"version\":\"{n}\","
                  f"\"created\":\"2026-10-2{n[-1]}T10:00:00\","
                  f"\"setup\":{{\"host\":\"{host}\"}}}}' > ~/miniforge3/envs/cubevis-{n}/cubevis-setup.json")
    r = _run(home, "--yes", "--answer", "remove=none", "--cleanup", HOST)
    out = _flat(r)
    assert r.returncode == 0 and "Nothing removed" in out, r.stdout
    assert "Remove which? (numbers separated by spaces; 'none' for none) [1 2]" in out   # Enter: the default
    assert "cubevis-0.0.1" in out and "cubevis-0.0.2" in out
    assert "made from this computer, 2026-10-21" in out and "made from gui2, 2026-10-22" in out
    assert "envs/alt" not in out and "envs/hrs" not in out and "envs/plain" not in out
    assert len(_made()) == 2
    r = _run(home, "--yes", "--answer", "remove=2", "--cleanup", HOST)
    assert r.returncode == 0, r.stdout
    assert [os.path.basename(p) for p in _made()] == ["cubevis-0.0.1"]
    r = _run(home, "--yes", "--cleanup", HOST)                            # the default
    assert r.returncode == 0, r.stdout
    assert _made() == []
    r = _run(home, "--yes", "--cleanup", HOST)
    assert r.returncode == 0 and "setup has made no environment on compute" in _flat(r)


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_a_kernel_whose_environment_is_gone(home, alice_tidy):
    """A kernel's environment removed on the node (by hand, or by setup from
    another computer): the launcher says so, and setup HOST offers to give
    the kernel another (default; name, directory and variables kept), to
    forget it, or to keep it flagged."""
    r = _host(home, "--answer", "workdir=~", "--answer", "env_vars=OMP_NUM_THREADS=2", route=DIRECT)
    assert r.returncode == 0, r.stdout                                     # kernel compute on hrs
    _as_alice("mv ~/miniforge3/envs/hrs ~/hrs.off")
    # setup check: flagged, with the launcher's own message.
    r = _run(home, "check")
    assert r.returncode == 1
    out = _flat(r)
    assert "is gone from this node (removed?)" in out and "gives the kernel another" in out
    # Keep: still flagged; diagnose says the same.
    r = _host(home, "--answer", "env_gone=k", route=DIRECT)
    assert r.returncode == 1 and "[r]eplace its environment" in _flat(r)
    assert S.load().section("kernels")["compute"]["status"] != "ok"
    r = _run(home, "diagnose", HOST)
    assert "not found on compute -- removed? python -m cubevis.setup" in _flat(r)
    # Replace (the default): setup makes its own (nothing else is usable), the kernel keeps its settings.
    r = _host(home, route=DIRECT, CUBEVIS_SETUP_TEST_INSTALL=_install_hook(), **FAST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "kernel environment: compute:" in out and "gone)" in out
    st = S.load()
    k = st.section("kernels")["compute"]
    assert k["status"] == "ok" and k["env"] == {"OMP_NUM_THREADS": "2"}
    assert "cubevis-" in st.section("environments")[k["environment"]]["prefix"]
    assert not any("/envs/hrs" in (e.get("prefix") or "") for e in st.section("environments").values())
    # Forget: that one gone too, the kernel and its environment's record go.
    _as_alice("rm -rf ~/miniforge3/envs/cubevis-*")
    r = _host(home, "--answer", "env_gone=f", route=DIRECT)
    out = _flat(r)
    assert "forgot kernel: compute" in out, r.stdout
    st = S.load()
    assert "compute" not in st.section("kernels") and not st.section("environments")


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_pythonhome_for_a_hosts_kernels(home, alice_envs):
    """``setup HOST --pythonhome`` (sshpyk PR 13's autofs case): the host's
    kernels' launchers set PYTHONHOME to their environment's base prefix,
    the kernel still starts; status says so, diagnose times Python's start
    with and without it; ``--no-pythonhome`` takes it out."""
    r = _host(home, "--answer", "workdir=~", "--answer", "env_vars=none", route=DIRECT)
    assert r.returncode == 0, r.stdout
    st = S.load()
    k = st.section("kernels")["compute"]
    assert not k["pythonhome"]
    base = st.section("environments")[k["environment"]]["base_prefix"]
    assert base
    launcher_text = lambda: _as_alice(f"cat {k['launcher']}").stdout
    assert "PYTHONHOME" not in launcher_text()
    r = _host(home, "--pythonhome", route=DIRECT)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert f"PYTHONHOME: kernel compute: set ({base})" in out
    assert f"export PYTHONHOME={base}" in launcher_text()
    assert S.load().section("kernels")["compute"]["status"] == "ok"
    assert "sets PYTHONHOME" in _flat(_run(home, "status"))
    # diagnose does not time the start again (a minute where it is slow) ...
    r = _run(home, "diagnose", HOST)
    out = _flat(r)
    assert f"kernel compute sets PYTHONHOME={base} (compute: your choice); Python's start not " \
           f"timed again (diagnose {HOST} --full does)" in out, r.stdout
    assert "Python starts in" not in out
    # ... unless asked.
    r = _run(home, "diagnose", HOST, "--full")
    out = _flat(r)
    assert f"Python starts in" in out and f"with PYTHONHOME={base} in" in out, r.stdout
    assert "kernel compute sets it" in out
    r = _host(home, "--no-pythonhome", route=DIRECT)
    assert r.returncode == 0 and "PYTHONHOME: kernel compute: not set" in _flat(r)
    assert "PYTHONHOME" not in launcher_text()
    r = _run(home, "--pythonhome", "status")
    assert r.returncode == 2 and "--pythonhome goes with a host" in r.stderr


@needs_rig
@needs_ssh
def test_rig_a_changed_host_key_is_refused_and_named(home, alice_envs, tmp_path):
    """Setup's known-hosts file is checked (accept-new: a changed key is
    refused, never replaced): setup says which file, the wrapper why."""
    r = _host(home, "--answer", "environment=none", route=DIRECT)
    assert S.load().nodes()["compute"]["status"] == "ok", r.stdout
    kh = os.environ["CUBEVIS_SETUP_KNOWN_HOSTS"]
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp_path / "k")], check=True)
    fake = (tmp_path / "k.pub").read_text().split()[:2]
    with open(kh) as f:
        lines = f.read().splitlines()
    with open(kh, "w") as f:
        for l in lines:
            parts = l.split()
            f.write(" ".join([parts[0], *fake]) + "\n" if "2202" in parts[0] else l + "\n")
    subprocess.run(["ssh", "-O", "exit", "-F", str(G.config_path()), "example-compute"],
                   capture_output=True)                                # a fresh login
    r = _host(home, "--answer", "environment=none", route=DIRECT)
    out = _flat(r)
    assert r.returncode == 1
    assert "does not match the one recorded before" in out and "ssh-keygen -R compute.example.test" in out, r.stdout
    assert f"(~/known_hosts" in out or f"({kh}" in out or "known_hosts" in out
    w = subprocess.run([str(G.wrapper_path()), "-F", str(G.config_path()), "example-compute", "true"],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60,
                       env=_env(home))
    assert "is not the one recorded (known_hosts)" in " ".join(w.stderr.split()), w.stderr


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_redo_asks_the_settings_again_not_the_logins(home, alice_envs):
    """``--redo HOST`` on a host set up before: the kernels' settings are
    asked again; the logins, which work, are checked, not redone (Darrell
    2026-11-03: a working key login was reported refused under --redo)."""
    r = _host(home, "--answer", "workdir=~", "--answer", "env_vars=none", route=DIRECT)
    assert r.returncode == 0, r.stdout
    r = _run(home, "--yes", "--redo", *DIRECT, *STORE, "--answer", "workdir=~",
             "--answer", "env_vars=OMP_NUM_THREADS=3", HOST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "FAIL" not in out and "does not accept a key" not in out
    assert "ok Log in to the node compute (alice@compute.example.test) without typing" in out
    assert "Kernel compute:" in out                                    # its settings, asked
    assert S.load().section("kernels")["compute"]["env"] == {"OMP_NUM_THREADS": "3"}


def _stop_waiting_for_a_making(home, seconds):
    """Setup, with nothing usable on the node (hrs set aside, out of conda's
    list), starts an environment that takes *seconds* to make and is
    interrupted (Ctrl-C: what a closed laptop does to the polling) while it
    is being made.  ``(hook, args, what the first run said)``."""
    import pexpect
    _as_alice("mv ~/miniforge3/envs/hrs ~/hrs.off")
    hook = _install_hook(before=f"sleep {seconds}")
    args = ["--yes", *DIRECT, *STORE, "--answer", "inside=127.0.0.0/8", "--answer", "workdir=~",
            "--answer", "env_vars=none", HOST]
    import signal
    # A pytest started in the background (nohup ... &) has SIGINT ignored, and
    # that is inherited: Python would then never raise KeyboardInterrupt.
    p = pexpect.spawn(sys.executable, ["-m", "cubevis.setup", *args],
                      env=_env(home, CUBEVIS_SETUP_TEST_INSTALL=hook, **FAST),
                      encoding="utf-8", timeout=120, dimensions=(50, 200),
                      preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
    p.expect(r"installing cubevis \(pip\) \.\.\.")
    p.sendintr()
    p.expect(r"Stopped waiting")
    p.expect(pexpect.EOF)
    first = " ".join(p.before.split())
    p.close()
    assert p.exitstatus == 1 and "goes on being made on compute" in first, first
    assert not S.load().section("kernels")
    return hook, args, first


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_stopping_to_wait_does_not_stop_the_work_and_a_rerun_waits_for_it(home, alice_tidy):
    """Ctrl-C while it is being made: the worker goes on on the node.  Run
    again while it still does (login and discovery take several seconds, so
    it is made to take longer), setup waits for that one instead of starting
    another, and finishes the job."""
    hook, args, _first = _stop_waiting_for_a_making(home, 30)
    r = _run(home, *args, CUBEVIS_SETUP_TEST_INSTALL=hook, **FAST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "An environment is being made on compute" in out and "Making an environment for" not in out, r.stdout
    assert len(_made()) == 1
    log = _as_alice("cat ~/.config/cubevis/make/cubevis-*.log").stdout
    assert log.count("create -y -p") == 1                                  # made once
    assert S.load().section("kernels")["compute"]["status"] == "ok"


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_an_environment_finished_while_setup_was_away_is_simply_found(home, alice_tidy):
    """The laptop was closed for the rest of it: by the next run the
    environment is complete, with its marker, so discovery lists it (made by
    setup, same kernel-side code) and it is used -- nothing is made again."""
    hook, args, _first = _stop_waiting_for_a_making(home, 2)
    time.sleep(3)
    r = _run(home, *args, CUBEVIS_SETUP_TEST_INSTALL=hook, **FAST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "Making an environment" not in out and "is being made" not in out
    assert "made by setup, cubevis" in out and "same kernel-side code as here" in out
    made = _made()
    assert len(made) == 1
    st = S.load()
    e = st.section("environments")[st.section("kernels")["compute"]["environment"]]
    assert e["prefix"] == made[0] and e["marker"]["schema"] == 1
    assert st.section("kernels")["compute"]["status"] == "ok"
    log = _as_alice("cat ~/.config/cubevis/make/cubevis-*.log").stdout
    assert log.count("create -y -p") == 1


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_a_failed_creation_says_why_and_the_next_run_goes_on(home, alice_tidy):
    _as_alice("touch ~/fail-conda-create")
    args = ["--answer", "environment=new", "--answer", "make_env=y", "--answer", "workdir=~",
            "--answer", "env_vars=none"]
    r = _host(home, *args, route=DIRECT, CUBEVIS_SETUP_TEST_INSTALL=_install_hook(), **FAST)
    out = _flat(r)
    assert r.returncode == 1, r.stdout
    assert "could not be made: conda create failed" in out and "fake conda: solver failed" in out
    assert "Run this again to try again from the step that failed" in out
    assert not S.load().section("kernels")
    _as_alice("rm ~/fail-conda-create")
    r = _host(home, *args, route=DIRECT, CUBEVIS_SETUP_TEST_INSTALL=_install_hook(), **FAST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "An environment stopped on compute" in out and "stopped at creating the environment" in out
    assert "is made" in out
    log = _as_alice("cat ~/.config/cubevis/make/cubevis-*.log").stdout
    assert "conda env remove -y -p /home/alice/miniforge3/envs/cubevis-" in log   # the partial prefix
    assert log.count("create -y -p") == 2 and log.count("-> exit 1") == 1
    assert S.load().section("kernels")["compute"]["status"] == "ok"
    assert len(_made()) == 1


def test_cleanup_goes_with_a_host_only(home):
    r = _run(home, "--cleanup", "status")
    assert r.returncode == 2 and "--cleanup goes with a host" in r.stderr
    r = _run(home, "--cleanup", "--kernel", "k", "somewhere.example.org")
    assert r.returncode == 2 and "do not go together" in r.stderr
    r = _run(home, "--yes", "--cleanup", "unknown.example.org")
    assert r.returncode == 1 and "setup does not know unknown.example.org" in _flat(r)


def test_devel_goes_with_a_host_only(home):
    r = _run(home, "--devel", "status")
    assert r.returncode == 2 and "--devel goes with a host" in r.stderr
    r = _run(home, "--devel", "--cleanup", "somewhere.example.org")
    assert r.returncode == 2 and "--devel goes with a host" in r.stderr


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_devel_makes_then_updates_this_computers_development_environment(home, alice_tidy):
    """``setup HOST --devel``: a wheel of this checkout is built here and
    copied to the node, this computer's development environment
    (``cubevis-devel-gui1``) is made from it and is the kernel's first
    choice; a rerun with the same code builds nothing; once the environment
    has other code, the next --devel updates it in place (its marker says so)
    and the kernel works again.  (The install hook stands in for pip, as for
    setup's other environments on the rig.)"""
    hook = _install_hook()
    r = _host(home, "--devel", "--answer", "workdir=~", "--answer", "env_vars=none",
              route=DIRECT, CUBEVIS_SETUP_TEST_INSTALL=hook, timeout=900, **FAST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "Building a wheel of this checkout" in out and "Making this computer's development" in out
    prefix = f"{ENVS}/cubevis-devel-gui1"
    assert _made() == [prefix]
    wheels = _as_alice("ls ~/.config/cubevis/wheels/cubevis-devel-gui1").stdout.split()
    assert len(wheels) == 1 and wheels[0].startswith("cubevis-") and wheels[0].endswith(".whl")
    st = S.load()
    k = st.section("kernels")["compute"]
    e = st.section("environments")[k["environment"]]
    assert e["prefix"] == prefix and e["marker"]["devel"] is True and k["status"] == "ok"
    assert "setup's development environment" in out

    # Same code: nothing built, nothing changed.
    r = _host(home, "--devel", route=DIRECT, CUBEVIS_SETUP_TEST_INSTALL=hook, **FAST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "has this checkout's kernel-side code" in out and "Building a wheel" not in out

    # Other code there (the alt copy): without --devel the kernel says what to run ...
    _as_alice(f'SITE=$({prefix}/bin/python -c "import sysconfig; print(sysconfig.get_paths()'
              f'[\'purelib\'])") && sed -i "1s|.*|$HOME/alt-src|" "$SITE/kernel.pth"')
    r = _host(home, "--answer", "env_differs=k", route=DIRECT, **FAST)
    assert r.returncode == 1 and f"{HOST} --devel brings it this checkout's code" in _flat(r), r.stdout
    # ... and --devel updates it in place.
    r = _host(home, "--devel", route=DIRECT, CUBEVIS_SETUP_TEST_INSTALL=hook, timeout=900, **FAST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert "setup updates it in place" in out and "Kernels here that use it: compute" in out
    assert "has this checkout's code: cubevis" in out and "updating environment" in out
    assert _made() == [prefix]
    m = json.loads(_as_alice(f"cat {prefix}/cubevis-setup.json").stdout)
    assert m["devel"] is True and len(m["updated"]) == 1 and ".whl[visplot" in m["updated"][0]["spec"]
    assert S.load().section("kernels")["compute"]["status"] == "ok"

    # Retesting from scratch: forget the kernel, then --cleanup removes the
    # development environment (and its wheel) like any of setup's own.
    r = _run(home, "--yes", "kernel", "compute", "--forget")
    assert r.returncode == 0 and "kernel compute forgotten" in _flat(r), r.stdout
    r = _run(home, "--yes", "--answer", "remove=1", "--cleanup", HOST)
    assert r.returncode == 0 and "removed ~/miniforge3/envs/cubevis-devel-gui1" in _flat(r), r.stdout
    assert _made() == []
    assert _as_alice("ls ~/.config/cubevis/wheels").stdout.split() == []


@needs_rig
@needs_ssh
@needs_kernel_py
def test_rig_devel_adds_a_devel_kernel_beside_one_with_other_code(home, alice_tidy):
    """``--devel`` at a kernel whose code differs (on alt, by the override):
    the default is a second kernel, ``compute-devel``, in the development
    environment with its directory and variables; the kernel itself is left
    on alt.  The next ``--devel`` offers no other."""
    r = _host(home, "--answer", "environment=~/miniforge3/envs/alt", "--answer", "workdir=~/visplot-data",
              "--answer", "env_vars=OMP_NUM_THREADS=2", "--answer", "kernel=compute", route=DIRECT,
              CUBEVIS_ALLOW_MISMATCH="1")
    assert r.returncode == 0, r.stdout
    hook = _install_hook()
    r = _host(home, "--devel", route=DIRECT, CUBEVIS_SETUP_TEST_INSTALL=hook, timeout=900, **FAST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert ("[a] add a new kernel, compute-devel (named next), that runs in cubevis-devel-gui1, "
            "with compute's directory and variables; compute stays in alt, unchanged") in out
    assert "[r] move compute itself to another environment" in out and "added kernel" in out
    st = S.load()
    k, d = st.section("kernels")["compute"], st.section("kernels")["compute-devel"]
    envs_ = st.section("environments")
    assert envs_[k["environment"]]["prefix"].endswith("/envs/alt")              # left as it was
    assert envs_[d["environment"]]["prefix"] == f"{ENVS}/cubevis-devel-gui1"
    assert d["devel_of"] == "compute" and d["status"] == "ok"
    assert d["workdir"] == k["workdir"] == "/home/alice/visplot-data"
    assert d["env"] == k["env"] == {"OMP_NUM_THREADS": "2"}
    r = _host(home, "--devel", route=DIRECT, CUBEVIS_SETUP_TEST_INSTALL=hook, **FAST)
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert ("Kernel compute-devel (made with --devel) runs this checkout's code, in "
            "cubevis-devel-gui1; kernel compute stays in alt, unchanged") in out
    assert sorted(S.load().section("kernels")) == ["compute", "compute-devel"]


def test_status_of_one_kernel_gives_all_its_names(home):
    """``status NAME``: the kernel's names in one place -- what to pass as
    kernel_name=, its environment's directory on the node, its conda name,
    what it is, setup's name for it and how to change it; an environment
    by its conda name lists its kernels; an unknown name says what there is."""
    st = S.load()
    st.add_network("cv", login_host=None, user="jo")
    st.add_node("zuul06", network="cv", hostname="zuul06.cv.example.org")
    st.nodes()["zuul06"]["home"] = "/home/jo"
    st.add_environment("cubevis-1.1.8-zuul06", network="cv", python="/c/envs/cubevis-1.1.8/bin/python",
                       prefix="/c/envs/cubevis-1.1.8", hosts=["zuul06"])
    e = st.section("environments")["cubevis-1.1.8-zuul06"]
    e.update(cubevis="1.1.8", python_version="3.12.16", fingerprint="k2-999feb8aa20bee35b483",
             marker={"schema": 1, "name": "cubevis-1.1.8", "version": "1.1.8",
                     "tool": "/c/bin/mamba", "setup": {"host": "gui1"}})
    st.add_kernel("zuul06-visplot", environment="cubevis-1.1.8-zuul06", workdir="/home/jo/casa",
                  env={"OMP_NUM_THREADS": "8"})
    st.add_kernel("other", environment="cubevis-1.1.8-zuul06")
    S.save(st)
    r = _run(home, "status", "zuul06-visplot")
    out = _flat(r)
    assert r.returncode == 0, r.stdout
    assert 'kernel_name="zuul06-visplot"' in out
    assert "environment /c/envs/cubevis-1.1.8 (on node zuul06)" in out
    assert "conda name cubevis-1.1.8 (what mamba env list shows)" in out
    assert "setup's own, for cubevis 1.1.8" in out and "setup's name cubevis-1.1.8-zuul06" in out
    assert "mamba activate /c/envs/cubevis-1.1.8" in out and "also used by kernel other" in out
    assert "starts in ~/casa; sets OMP_NUM_THREADS=8" in out
    r = _run(home, "status", "cubevis-1.1.8")
    assert r.returncode == 0 and "kernels other, zuul06-visplot" in _flat(r), r.stdout
    r = _run(home, "status")
    assert "used by kernels other, zuul06-visplot" in _flat(r)
    assert "kernel zuul06-visplot: environment /c/envs/cubevis-1.1.8" in _flat(r)
    r = _run(home, "status", "nope")
    assert r.returncode == 1 and "no kernel or environment 'nope'" in _flat(r)
    r = _run(home, "--yes", "kernel", "other", "--forget")
    assert r.returncode == 0 and "kernel other forgotten" in _flat(r), r.stdout
    assert "--cleanup HOST lists setup's environments" in _flat(r)
    st = S.load()
    assert "other" not in st.section("kernels") and "cubevis-1.1.8-zuul06" in st.section("environments")


def test_a_new_kernel_name_starting_with_cubevis_is_refused(home):
    r = _run(home, "--yes", "--kernel", "cubevis-devel", "somewhere.example.org")
    assert r.returncode == 1 and "choose a name without cubevis in front" in _flat(r), r.stdout
