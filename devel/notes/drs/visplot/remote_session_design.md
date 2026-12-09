# Remote sessions and `python -m cubevis.setup` -- design

Status: proposal, 2026-10-17; stages 1-2 built (to 2026-11-03), then
parked 2026-11-04 -- what is left, with estimates:
`hrs_handoff_2026-11-04_sessions.md` (and, for iclean,
`hrs_handoff_2026-11-04_iclean_remote.md`).  Supersedes the bash
`setup/cubevis-setup` (section 22 of `hrs_h8_consolidation_prep.md`) once
its stages land; that script stays until stage 4.

## 1. Goals

* Setting up, extending and checking remote kernels without a cubevis
  checkout: the tooling ships in the `cubevis` package.
* The same release on both sides, by construction: setup installs (or
  tells you how to install) the release it is part of.
* **Networks** of nodes behind one login host, many nodes per network,
  several networks per user.
* **Kernels decoupled from nodes**: a kernel is an environment on a
  network's shared filesystem; the node is chosen per session. A cluster
  reservation that moves to new nodes changes nothing but the node.
* **One remote kernel per local Python session**; several local sessions
  may each use a different node at the same time.
* A **session object** that can be found again (from the state file),
  asked about its health, and diagnosed; later, detached and reattached
  after the laptop changes networks.
* Configure-style interaction (walk through, explain, ask, change, test);
  flags only pre-fill answers.

Not goals: anything specific to one site or scheduler (a generic query
hook instead, section 7); upgrading remote environments automatically
(setup checks and prints the commands, section 8); Windows.

## 2. The pieces

```
bootstrap (bash, once)      Miniforge + the cubevis environment + pip install cubevis
python -m cubevis.setup     Configure-style: networks, nodes, environments, kernels, checks
~/.config/cubevis/state.json        the source of truth (section 3)
~/.config/cubevis/ssh/{config,rules}   generated from it on every change
~/.config/cubevis/bin/ssh           the wrapper (package data, copied)
cubevis.remote.Session      where a kernel runs; starts it; health; diagnostics
VisibilityPlotter(..., session=s)   (and the iclean demos)
```

Package layout (new):

```
cubevis/setup/__main__.py      python -m cubevis.setup
cubevis/setup/state.py         load/save/migrate state.json (atomic, schema version)
cubevis/setup/sshgen.py        state -> ssh/config, ssh/rules
cubevis/setup/ui.py            say/ask/confirm/changes/record (Configure style)
cubevis/setup/steps/*.py       local, network, node, environment, kernel, check
cubevis/setup/remote.py        run a bash script on a node (bash -s through the wrapper)
cubevis/setup/data/ssh         the wrapper (perl)          } package data
cubevis/setup/data/probe.sh    read-only look at a node    } (from setup/lib/)
cubevis/setup/data/remote-setup.sh   conda + environment  }
cubevis/remote/session.py      Session
```

## 3. State: `~/.config/cubevis/state.json`

One JSON file (readable, diffable, standard library only), written to a
temporary file and renamed. `schema` allows migrations. Passwords are
never in it (they stay in the password stores). Problems are *flagged*,
not deleted: `status`, `last_checked`, `last_error`; ~~`setup prune` offers
to remove what is flagged~~ (dropped 2026-11-02: `status` and `diagnose`
flag what is gone, and `setup HOST` offers to replace or forget a kernel
whose environment is gone).

```json
{
  "schema": 1,
  "local": {
    "conda": "/Users/jo/miniforge3/bin/conda", "env": "cubevis",
    "python": "/Users/jo/miniforge3/envs/cubevis/bin/python",
    "store": "keychain", "ssh_include": false
  },
  "networks": {
    "cv": {
      "login": {"host": "login.example.org", "user": "jo", "port": 22,
                "password": true, "service": "cubevis-ssh"},
      "user": "jo", "password": true, "service": "cubevis-ssh",
      "node_pattern": "*.cv.example.org", "domain": "cv.example.org",
      "shared_fs": true, "default_node": "node140",
      "query": {"host": "head1", "command": "squeue -h --me -o %N | xargs -r scontrol show hostnames"}
    }
  },
  "nodes": {
    "node140": {"network": "cv", "hostname": "node140.cv.example.org",
                "alias": "cv-node140", "status": "ok",
                "last_checked": "2026-10-17T16:30", "last_error": null}
  },
  "environments": {
    "cv-main": {"network": "cv",
                "python": "/home/jo/miniforge3/envs/cubevis/bin/python",
                "conda": "/home/jo/miniforge3/bin/conda", "env": "cubevis",
                "cubevis": "1.0.97", "checked_on": "node140",
                "status": "ok", "last_checked": "2026-10-17T16:31"}
  },
  "kernels": {
    "hrs": {"environment": "cv-main", "launch_timeout": 120}
  },
  "sessions": {
    "b3f1": {"kernel": "hrs", "node": "node140", "local_pid": 4242,
             "started": "2026-10-17T16:40", "persistent_file": null}
  }
}
```

* **network**: the login host (one per network; a user can have several
  networks), how nodes are named (`node_pattern` for the wrapper's rules;
  `domain` to complete short names), whether nodes share a filesystem,
  the default node, the optional node query (section 7).
* **node**: a real host in a network; `alias` is its ssh name in the
  generated config (sshpyk requires alias != host name).
* **environment**: a Python on a network's shared filesystem (or on one
  node, when `shared_fs` is false), with what is needed to write upgrade
  commands (`conda`, `env`) and the cubevis version last seen.
* **kernel**: an environment plus launch options. Users name kernels;
  most networks will have one environment and one kernel.
* **session**: written when a Session starts a kernel, removed on clean
  shutdown; what is left over is found by `Session.list()` /
  `setup status` (and later reattached, section 10).

`ssh/config` (one `Host` per node and login host) and `ssh/rules`
(`node_pattern` and the login host per network, so new nodes need no new
rule) are regenerated from this on every change. `~/.ssh/config` is never
needed (optional `Include`, as in the bash setup).

## 4. Session

```python
from cubevis.remote import Session

s = Session("hrs", node="node140")   # kernel name; node optional (default node, or asks)
s                                     # repr: kernel, network, node, state, versions
s.check()                             # health report (section 9), returns a result object
s.start()                             # start the kernel now (else on first use)
vp = VisibilityPlotter(ms="/data/x.ms", session=s)
s.close()                             # shut the kernel down, forget the session record
Session.list()                        # sessions recorded in state.json (live or left over)
Session.attach("b3f1")                # later (section 10)
```

* One Session = one remote kernel = one node. Several local Python
  processes may each have a Session on a different node.
* `VisibilityPlotter(backend="remote", kernel_name=...)` keeps working
  (a plain Jupyter kernel definition, local or sshpyk-made);
  `session=` is the new way and implies `backend="remote"`.
* Whether several plotters in one Python session share one kernel (one
  worker each) is an open question (section 12); stage 3 keeps today's
  one-kernel-per-plotter behaviour behind the Session interface so that
  can change without changing callers.

## 5. Starting a kernel for a session

*As built (stage 2c-2d):* setup writes, on the node, a **launcher** per
kernel (`~/.config/cubevis/launch/<computer>/<kernel>.sh`: working
directory, variables, PYTHONHOME, a check that the environment is still
there) and gives its path as `remote_python`; here, `python -m
cubevis.setup jupyter` writes an ordinary Jupyter kernel definition
(`cubevis-<kernel>`) per kernel (and node).  The in-memory spec below is
still the plan for stage 3 (the node chosen per session).

No kernel definition file per node. The Session builds one in memory and
gives it to jupyter_client through its public trait:

```python
class _SessionSpecs(KernelSpecManager):          # jupyter_client.kernelspec
    def get_kernel_spec(self, name):             # only the session's name
        return KernelSpec(argv=[local_python, "-m", "sshpyk.kernelapp", ...],
                          metadata={"kernel_provisioner": {
                              "provisioner_name": "sshpyk-provisioner",
                              "config": {"ssh": wrapper, "ssh_config": generated_config,
                                         "ssh_host_alias": node.alias,
                                         "remote_python": env.python,
                                         "remote_kernel_name": "python3",
                                         "launch_timeout": ...}}})

AsyncKernelManager(kernel_name=..., kernel_spec_manager=_SessionSpecs(...))
```

**Verified (2026-10-17, ssh test rig, two hops with passwords):** a
remote kernel started and answered from a spec that exists only in
memory (`kernel_name="not-on-disk"`), with the wrapper and the generated
ssh config. In-process, the provisioner named in the metadata does the
launch; the spec's `argv` is not run (it matters only when sshpyk runs as
a standalone kernel app), so the Session can give a harmless one. `RemoteReductionContext`
takes a kernel-manager factory from the Session instead of a bare
`kernel_name`. Before starting: Jupyter's runtime directory exists
(already fixed), the wrapper and generated config exist, the node is not
flagged.

## 6. `python -m cubevis.setup`

Configure style, as in the bash script: each step checks, explains,
lists its changes, asks, makes them, tests; failure offers retry / skip /
quit; every change goes to `changes.log`, every command to `setup.log`.
Plain `python -m cubevis.setup` walks through whatever is not done yet;
sub-commands go straight to one part, with flags pre-filling answers:

```
python -m cubevis.setup                        # walk through what is missing
python -m cubevis.setup status                 # networks, nodes, kernels, sessions, flags
python -m cubevis.setup check [KERNEL|NODE]    # read-only; flags what fails
python -m cubevis.setup network [NAME]         # add/change a network (login host, naming, query)
python -m cubevis.setup node NETWORK [NAME...] # add nodes (typed, or from the query)
python -m cubevis.setup kernel [NAME]          # environment + kernel on a network
python -m cubevis.setup upgrade [KERNEL]       # versions; prints the commands for the node
# (prune: dropped 2026-11-02 -- setup HOST and status cover it)
```

Steps carried over from `setup/lib/*.sh`: tools check, wrapper install,
password stores (keychain, secret-tool, pass, gpg-file, command; gpg
unlocking in the terminal), login per hop (key first, then password,
shared entries), the optional `Include`, the read-only probe, the
generated per-node `remote-setup.sh` (run over ssh or copied), test data,
and the final kernel + plot test. Conda and the local environment move to
the bootstrap (section 11).

## 7. Finding nodes: an optional query per network

A network may have a query: a host to run it on (reached through the
login host like a node) and a shell command printing node names, one or
more per line. `setup node NETWORK` runs it and offers the names; new
names are added, missing ones are not deleted (flagged only if a check
fails). Nothing about any scheduler is built in; the example in the
prompt and docs is Slurm's
`squeue -h --me -o %N | xargs -r scontrol show hostnames`. Without a
query, names are typed (short names completed with the network's
domain).

## 7a. Login host optional; inside a network, no bastion (2026-10-19)

A network may have no login host: its nodes are reached directly.  When it
has one and also `inside` address ranges, this computer goes to the nodes
directly whenever it is inside the network, decided at each connection by
an OpenSSH `Match ... !exec "<python> -m cubevis.setup.inside NET"` block
that adds the ProxyJump only outside.  Inside means: the local address the
system would use to reach a node (resolved here) is in the ranges -- not
any local address (bridges, home networks).  Details and reasons:
`hrs_h8_consolidation_prep.md` section 28.

## 7b. Roles, hosts and environments (agreed with Darrell 2026-10-20)

Supersedes the parts of sections 3, 6 and 13 (stage 2) that assume setup
runs only where the plots appear and learns about nodes from outside
(`probe.sh`, a generated `remote-setup.sh`).

**Roles.**  Each run of setup is in one role: *GUI* (plots appear here;
kernels are started from here) or *node* (kernels run here).  The role
belongs to the run, not the host: a host may be both (two runs), and a
node of one network may be the GUI host for another.  Setup asks; when
`$SSH_CONNECTION` is set it suggests *node*.

**Node side** (`python -m cubevis.setup node-here [NETWORK]`; the walk-through
asks the role first): run logged in on the node, with a terminal.
Built in stage 2b part ii (`hrs_h8_consolidation_prep.md` section 31).
* Asks only what the node can answer: the network's name and domain, the
  user, an optional node query (tested on the spot).
* Environments: setup *asks* which to use; what it finds (`conda env
  list`, `mamba env list`, an active venv) only pre-fills the choices,
  and the user may type paths or give names.  Kinds: `conda`, `venv`,
  `python` (2026-10-21: `mamba` dropped -- the environments are the same),
  reported by the interpreter itself (2026-10-22, not asked): `conda-meta`
  in `sys.prefix` -> conda; `sys.prefix != sys.base_prefix` -> venv; else
  python.
  How cubevis was installed in each is *detected* from its packaging
  records (2026-10-22), since that, not the environment's kind, decides
  how it is upgraded: `conda-meta/cubevis-*.json` (a conda package), the
  dist-info's `direct_url.json` (a local checkout, editable or not, or a
  VCS URL) and `INSTALLER` (pip, uv).  Only for a conda package is a
  conda/mamba/micromamba `tool` recorded -- the one that listed the
  environment, else one found; asked only when none is found.
* Each chosen environment is tested by running its interpreter
  with a small script (Python version; cubevis and ipykernel import, and
  their versions); the cubevis running setup need not be in it.  Failures
  are recorded flagged, with the reason.
* **Only configured environments are used.**  A conda environment created
  later is invisible until setup on that host enables it.
* Records the host's addresses (candidate `inside` ranges for the GUI
  side) and writes `hosts/<id>/node/<network>.json`.
* Replaces the generated `remote-setup.sh` and its password plumbing.

**GUI side.**  `network` asks how this computer reaches the network
(directly, or through login host X; password and store), then reads the
nodes' `hosts/*/node/<network>.json` -- here when the home is shared with
the nodes, else over ssh (one connection reads them all on a shared home)
-- shows them, and records nodes, environments and a kernel per new
environment in `state.json`; nodes named only by the files are added and
logged in to (built in stage 2b part iii, `hrs_h8_consolidation_prep.md`
section 32).  The probe stays, as the GUI side's read-only check later
(versions, section 8; health, section 9).

**Launcher** (part iii).  Per environment `node-here` writes
`hosts/<id>/node/<network>/<env>.sh`, which a kernel's ssh runs instead
of python (sshpyk's `remote_python`): `cd` to the environment's working
directory (default home; asked, `--redo` to change), activation (venv:
`VIRTUAL_ENV`, `PATH`; conda: `CONDA_PREFIX`, `PATH` and the
environment's `etc/conda/activate.d/*.sh`, output to stderr), the
environment's variables (set on the node; nothing from the GUI side),
`exec python "$@"`.  Verified with a real sshpyk kernel on the test rig.

**Environments in the state.**  Each environment has `kind`, `python`
(resolved interpreter path; with the host, its identity), what is needed
to activate and upgrade it, and `hosts`: every node (on a shared
filesystem) or a list.  Several per host.  A kernel stays an environment
plus launch options; `Session(kernel, node=)` refuses a node the
environment is not on.  The GUI host's own configured environments are
kernels too, started locally with no ssh.

**An environment belongs to one network** (Darrell, 2026-10-21).  It may be
shared by that network's hosts through their common filesystem; it is not
shared across networks.  So:
* Identity is (network, interpreter path); `hosts` is every node of that
  network or a subset of them.  A kernel inherits its environment's
  network, so a kernel is single-network too.
* `Session(kernel, node=)` refuses a node of another network, before any
  ssh.
* Version checks, upgrade scripts and `prune` work per network: one check
  on any node covers a shared environment.
* The GUI host's own environments belong to a network of their own, *this
  host* (no ssh, no login host).
* Unhappy path, allowed but not helped: the same path visible from two
  networks (a home mounted at both sites) is two environment records, one
  per network, each configured and tested from its own side.  Setup does
  not link them; a version difference shows up in each network's check.

**On-site and off-site** (amends 7a).  The `inside` ranges are a positive
list: only from them does this computer go direct; from any other address
(a visitor network included) it uses the bastion.  Ranges come from the
node files (as candidates, confirmed by the user) and from
`network NET --inside-here`, run on-site, which first checks that a node
can be reached directly from here (at setup time only) and records the
current range only if it can.  No probing when a kernel starts.
Override, read by the inside test before the ranges:
`CUBEVIS_ROUTE_<network>=direct|bastion` (the name in capitals, other
characters as `_`; unset: the ranges decide).  ssh inherits it from the
Python process, so setting it before a session starts is enough; it also
applies to a plain `ssh` from that shell.  So that it always can, every
network with a login host gets the `Match ... exec` block, with or
without ranges (without: outside unless overridden).  Built in part iii.

**Shared `~/.config/cubevis`** (a home on NFS shared by the nodes and
possibly a GUI host).  Files are split by writer, so most have one
(built in stage 2b part i, 2026-10-21; `hrs_h8_consolidation_prep.md`
section 30):

```
state.json                     networks, nodes, environments, kernels (shared; locked, merged)
secrets/                       gpg-file passwords (shared, as ~/.gnupg is)
hosts/<id>/local.json          this computer as GUI: python, store, sessions
hosts/<id>/ssh/{config,rules}  generated per computer (its store; its python runs the inside test)
hosts/<id>/bin/ssh, scp        the wrapper, per computer (computers may run different cubevis)
hosts/<id>/{setup,changes}.log, backups/
hosts/<id>/node/<network>.json this computer as a node: environments, addresses (part ii)
```

* `<id>` is the short host name (first label, lower case; on macOS the
  `LocalHostName`, since `hostname` follows the network);
  `$CUBEVIS_HOST_ID` overrides it.
* ControlMaster sockets cannot live on NFS: they are in
  `/tmp/cubevis-<uid>/cm` (mode 700, owner checked), or
  `$CUBEVIS_RUNTIME_DIR`.  Not `$XDG_RUNTIME_DIR` as first planned: it is
  removed when the last login session ends, under running kernels.  The
  wrapper makes the directory again if a reboot or tmp cleaner removed it.
* Saves take a lock file (`O_EXCL`, holding host, pid, time; stale when
  its process is gone on this computer, or after 120 s -- not `flock`,
  unreliable on older NFS), re-read the file, and apply only what this run
  changed since it loaded: record by record, field by field; a field both
  changed takes this run's value; a removal beats a change to health
  fields only (`status`, `last_checked`, ...), loses to any other change.
* Records are keyed by stable names, so a rerun updates in place.
* Schema 1 (2a: `state.json` with `local` and `sessions`) is migrated on
  load; this computer's part is written to `hosts/<id>/local.json` at the
  first save; loading writes nothing.  The earlier layout's files
  (`ssh/`, `bin/ssh`, `cm/` in the directory itself, also the bash
  setup's) are left alone and named by setup: another computer sharing
  the directory may still use them.
* A computer that finds networks set up by another has no password store
  yet: its rules leave those hosts out (with a note), and the first login
  that needs one asks for the store, keeping the entry's name.

## 7c. The user's path: `python -m cubevis.setup HOST` (agreed with Darrell 2026-10-23)

Sections 6, 7, 7a and 7b were designed from the implementation outward:
networks, login hosts and node files as things the user sets up.  The user's
task is simpler: *my data is on HOST, which I can ssh to; make cubevis work
against it.*  Networks, routes and node files are setup's own bookkeeping,
shown only when something is ambiguous.  The pieces built in stage 2 stay
(state and locking, generated ssh files and the wrapper, password stores,
inside ranges and the route override, `envcheck`, launchers, the sync into
`state.json`); the front door and the order change.

**`python -m cubevis.setup HOST`** (a name or an address; anything that is
not a sub-command is a host):

1. **Route, from ssh itself.**  `ssh -G HOST` gives the real host name,
   user, port, identity file and any `ProxyJump` / `ProxyCommand` in the
   user's own `~/.ssh/config`: a bastion configured there is adopted (the
   generated config, used with `-F`, copies what it needs; the user's file
   is never changed).  Then a non-interactive login is tried: if it works,
   no bastion from here.  If not: a known network with the same domain
   offers its login host; only then is the user asked for one.  A host that
   needs a password gets it stored for the wrapper, as now.
2. **The network, inferred.**  Over ssh the node reports its full name,
   addresses with prefixes and home filesystem (what `node-here` gathers).
   Network = the node's domain plus its login host, named from the domain;
   a later host in the same domain joins it without a question.
3. **The environment, found or made from here.**  A stdlib-only discovery
   script goes to the node's `python3` over ssh (`ssh HOST python3 -`): it
   lists the conda environments (conda, mamba, micromamba) and checks each
   (`envcheck`).  cubevis need not be on the node.  Policy:
   * **What must match is the kernel-side code, exactly** (agreed with
     Darrell 2026-10-23): a *fingerprint*, computed, not maintained.
     Only the kernel side's entry points are declared (`ROOTS` in
     `cubevis/_fingerprint.py`: the worker and each registration module
     a worker loads by name); the modules they may run are found by
     following `import` statements in the source (built 2026-10-23,
     `hrs_h8_consolidation_prep.md` section 33); each side hashes those
     modules' tokens (comments, blank lines, docstrings and indentation
     width do not count), and the two must be equal.  Not the cubevis version
     (every release would need a new environment, most for GUI-only
     changes) and not a hand-maintained protocol number (it must cover
     the backends too, and a forgotten bump is a silent mismatch).  Any
     change to code that runs on the node -- protocol or bug fix --
     changes it, which is right: both need a new environment.  It also
     tells two development checkouts apart where `1.0.97.devN` cannot.
     `envcheck` computes it on the node; an environment without it (older
     cubevis) cannot be used.
   * **The list cannot drift**: a test imports the roots in a fresh
     interpreter and fails on any `cubevis` module imported there that the
     computed set does not hold.
   * **Not covered**: dependency versions (xarray-ms, arcae, ...).  Setup's
     environments resolve them once, at creation, and are not changed;
     pinning the kernel-side dependencies in the `visplot` extra would
     tighten that (open).
   * **Default: an environment of setup's own** with the local fingerprint
     (recognised by its name and a marker file in it, which records the
     fingerprint); when there is none, setup offers to create one for the
     local cubevis version, and offers to remove its own superseded
     environments that no kernel here uses, so they do not accumulate.
     Environments are named by the cubevis version that created them; a
     GUI-only release keeps the fingerprint and reuses them.
   * **Also listed**: the user's environments with the same fingerprint
     (and ipykernel), which the user may choose instead.
   * **Setup's environments are minimal and never modified** after
     creation: `<tool> create -y -n cubevis-<version> python=<local
     major.minor> pip`, then `python -m pip install "cubevis[visplot]==<version>"`
     inside it, plus a marker file (`<prefix>/cubevis-setup.json`: version,
     created, by which setup).  A new cubevis version gets a new
     environment.  The user's own environments are never installed into.
   * **conda only**: no conda, mamba or micromamba on the node -> setup says
     so and how to install Miniforge (conda-forge's installer: conda and
     mamba, with conda-forge as the channel), and stops for that host.
     No venv.
   * A development install here (editable, or a version not on PyPI)
     cannot be reproduced: setup lists the environments with cubevis and
     their versions and the user picks one.  Or, from a checkout, `setup
     HOST --devel` (2026-12-08, notes section 83): a wheel of the checkout
     goes into this computer's **development environment** there,
     `cubevis-devel-<computer>` -- made once, then updated in place by
     each `--devel`.  It is the only environment of setup's that changes
     after creation (it is the developer's own; no release's kernels use
     it); the rule above stands for every other.
   `node-here` stays for doing the same from the node itself.
4a. **Kernels: a name, a working directory, variables** (Darrell
   2026-10-23).  An environment is only the Python and its packages; what
   the user works *with* is a kernel: a name of the user's choosing, an
   environment, the kernels' working directory and environment variables,
   and launch options.  Several kernels may share one environment (say
   `tw-hya` and `hrs-imaging` on one `cubevis-1.0.97`), each with its own
   directory and variables.  `setup HOST` asks for the kernel's name
   (suggested), its working directory (default home) and variables; the
   launcher is per kernel (`hosts/<id>/node/<network>/<kernel>.sh`, written
   on the node over ssh); `setup HOST --kernel NAME` adds another kernel
   for a host already set up, without environment questions;
   `Session("tw-hya", node=...)` chooses it.  Environments become setup's
   business (found, made, reused by fingerprint, cleaned up), rarely
   named by the user -- which settles section 12's question of "kernel"
   versus "environment".  ("Kernel name", not "prefix": a prefix is a conda
   environment's directory.)  Until 2c, `node-here` keeps asking for the
   directory and variables per environment (stage 2b part iii); 2c moves
   them to kernels on both paths together.
4. **Proximity, remembered.**  The node's subnets are offered as inside
   ranges; `--inside-here` (or `--inside-now`, name open) adds where the
   laptop is when on site; `CUBEVIS_ROUTE_<NET>` overrides.  A plotting
   session on one node of the network reaching kernels on another is the
   same "inside" case.
5. **Accumulating.**  Each `setup HOST` adds to the same state; `status`,
   `check` (versions too), `prune` maintain it.

**Refinements, agreed with Darrell 2026-10-23** (they settle the pain
points reviewed that day; where they differ from the text above, they win):

* **One path.**  `node-here`, the node files (`hosts/<id>/node/`) and
  their sync into `state.json` are removed: everything is found from the
  computer the plots are on, over ssh.  The node keeps only what kernels
  need there -- launchers and setup's environments (with their markers).
  `envs.py`, `hostinfo.py`, `launcher.py` and `envcheck.py` live on as the
  pieces of the discovery script and of what setup writes on the node.
  ~~The plotting computer's own kernels: `setup --local`, the same flow
  without ssh.~~  Dropped 2026-11-02 (never built): visplot already runs
  on the plotting computer without a kernel or setup.
* **Clusters** are what the user names and sees ("network" stays
  internal): a name (`cvpost`), a node-name pattern (`cvpost*`), the
  route (login host), and the cluster's kernels.  `setup cvpost140` asks
  once whether the host is one of a cluster (name and pattern suggested);
  afterwards `Session("tw-hya", node="cvpost141")` works without setup
  for any node matching the pattern.  The first connection to a node not
  seen before checks that the kernel's python is there (the nodes are
  assumed to share the environment's filesystem) and says so plainly if
  not.
* **Kernels** carry a user-chosen name, the environment, the working
  directory and variables (4a), per cluster.
* **Environment location.**  Setup asks conda where it keeps
  environments (`conda config --show envs_dirs`, or the tool's
  equivalent) and shows that and the expected size before creating; the
  user may give another place.  When conda is missing, the advice is to
  install Miniforge on a fast shared filesystem every node sees (at NRAO
  a project or Lustre area rather than `$HOME`: slow, with a quota) and to
  put `CONDA_PKGS_DIRS` there too.  Creation runs detached on the node
  (`nohup`, a log file), setup polls it, and the marker file is written
  last, so a dropped connection (a closed laptop) resumes instead of
  starting over.
* **Fingerprint override.**  Only the local side compares (the node
  reports), so one local setting covers setup and sessions:
  `CUBEVIS_ALLOW_MISMATCH=1` or `Session(..., allow_mismatch=True)`, loud
  each time it acts.  For development, the developer installs the same
  code in an environment on the node (`pip install -e` of a clone or copy),
  and setup finds it by its fingerprint.  (`setup HOST --sync-checkout`,
  which copied the checkout there, was built and then removed on
  2026-11-02 -- see "Built (stage 2d ...)" below.  `setup HOST --devel`,
  2026-12-08, does it with a wheel into a development environment of
  setup's own: notes section 83.)
* **The user's ssh configuration is the reference** (what `ssh HOST`
  does); the configuration actually used is the minimal one setup
  generates from it and from the user's answers.  Minimal still carries
  every option that affects logging in, copied from `ssh -G HOST` where it
  differs from ssh's defaults (`ssh -G` with an empty configuration):
  user, port, identity and certificate files, `IdentitiesOnly`, GSSAPI
  (Kerberos), PKCS#11, proxy.  Setup tests the login with the generated
  configuration before saving anything.
* **Two-factor**: connection sharing makes it one interactive login per
  `ControlPersist` window.  A session checks for a live shared connection
  first; when there is none (laptop asleep, expired) and the host is
  marked `--2fa`, it stops naming the one command to run in a terminal,
  rather than failing inside sshpyk.  The stored-password wrapper stays for
  hosts without a second factor.

**Diagnostics, on both sides** (ssh is intricate; these are part of the
design, not extras):

* **On the node**: the discovery script runs by hand,
  `python3 -m cubevis.setup.discover` (or the file itself with any
  `python3`), read-only, printing what setup would receive: the conda
  tools, each environment's check (versions, fingerprint, how cubevis was
  installed, the import error), the host's name, addresses, home
  filesystem.  Setup prints this command after a failure on a node.
* **Here**: `python -m cubevis.setup diagnose HOST` (read-only): what the
  user's ssh makes of HOST (`ssh -G`) next to what the generated
  configuration makes of it; the route decision (`inside -v`, the
  override); the shared connection's state; a login attempt through the
  wrapper with its `--explain` and the last lines of ssh's verbose output;
  the fingerprints here and there.

**The fingerprint at run time** (stage 3): the kernel side reports its
fingerprint (and cubevis version) in the opening `configure` round trip; a
mismatch stops the session naming both, instead of failing later on a
message.  setup's check is advisory; this one is definitive.

**Built (stage 2c step 2, 2026-10-23; `hrs_h8_consolidation_prep.md`
section 35).**  `setup HOST` as the one path (`hostsetup.py`): placement
(known node, a cluster's pattern, a known domain, else a new network whose
route is still asked -- step 4 -- and whose name is made from the domain),
logins, discovery (`discover.py`, Python 3.6 and later, sent as `python3 -`),
the cluster question, inside ranges, the environment by fingerprint (none
usable: what to do; creation is step 3), the kernel with its launcher at
`~/.config/cubevis/launch/<gui-id>/<kernel>.sh` on the node, tested by
running it.  State schema 3 (`clusters`; kernels carry their settings).
`node-here`, the node files and their sync are gone.

**Built (stage 2c step 3, 2026-10-28; `hrs_h8_consolidation_prep.md`
section 43).**  Setup's own environments (`envmake.py`, `hostsetup.py`): a
stdlib program sent to the node (`plan`, `start`, `status`, `remove`) whose
worker runs detached, records each finished step (resumable) and writes the
marker last; setup polls it.  Offered when no environment is usable, or on
the answer `new`; running setup again waits for a job still running, offers
to go on from the step a stopped one reached, and finds a finished one by its
marker.  `create -p` with an explicit prefix (the user is shown the place;
`-n` would take the first writable `envs_dirs` entry).

**`python -m cubevis.setup --cleanup HOST`** (built, section 43): lists
setup's own environments on HOST (by marker), with whether a kernel here still
uses them, and removes the ones chosen (`<tool> env remove -y -p`, only where
the marker is valid -- the node never deletes files itself); the state is
updated.  The user's environments are not listed.  Refinement: the marker
records which computer's setup made the environment; the default selection
(and the offer after `setup HOST`, default no) is only what *this* computer
made, that no kernel here uses and that differs from this computer's
kernel-side code -- another computer's kernels may be using what this one's
state knows nothing about, so removing one of those needs a yes of its own.

**Built (stage 2c step 4, 2026-10-31; `hrs_h8_consolidation_prep.md`
section 45).**  `sshopts.py`: the login options of the user's `ssh -G` that
differ from ssh's defaults are copied into each generated host block, read
at every write (never stored); a `ProxyJump` is adopted as the login host
(several hops: the last), without questions; otherwise a non-interactive
login with the user's ssh sets the default of the login-host question (still
asked when reached directly: off site later).  The login is tested before
anything is kept (a new host whose login fails is forgotten).  `setup
diagnose HOST` (`diagnose.py`) as described above.  `--2fa`: a
`twofactor=yes` rule; the wrapper lets the user log in in a terminal and
otherwise stops naming the command.

**Built (stage 2d, development installs, 2026-10-31; section 46) -- and
removed (2026-11-02, Darrell; section 50).**
`sync.py`: `--sync-checkout` copies the checkout cubevis is imported from
(package + build files, a tar stream over setup's ssh, swapped in whole) to
setup's `cubevis-dev-<computer>`, installed editable (the version given to
the build), copied again on each run (pip only when `pyproject.toml`
changed), the host's kernels offered the move to it; `--wheel PATH` (or the
wheel cubevis was installed from) is what setup's environment is made from.
Removed: copying code over ssh is error-prone, the feature is one more
configuration path orthogonal to the rest, its users are the few developers
of the kernel side -- who are also the ones best able to install the code in
an environment of their own, which setup then finds by fingerprint -- it
would see little use and so drift, and on NRAO's autofs/Lustre nodes the
environment creation it relied on is slow anyway.  Kept from it: a checkout
without an installed version gets one from git, and a checkout whose
kernel-side code is a release's is served by that release (`checkout.py`,
`releases.py`).  When nothing matches, setup says how to make an
environment with the same code.

**Fixed and extended 2026-11-01 (`hrs_h8_consolidation_prep.md` sections
47, 48).**  The fingerprint left out nothing the build writes, so every
wheel differed from its source and every release from the next: now
`cubevis/__version__.py` does not count (algorithm `k2`), and the node
computes with the code sent from here.  A release carries its own
fingerprint, stamped into its PyPI description by a pdm-backend build hook
(`pdm_build.py`); setup reads the stamps (`releases.py`), falling back to
the checkout's nearest git tag, so a checkout whose kernel code is a
release's is served by that release from PyPI.

**Two-factor logins** (none now; announced for later).  A flag on the host
(`--2fa`, name open) records that its login host asks for a second factor:
no stored password is used for it; setup and sessions need the shared
connection opened interactively (`ssh -fN <alias>` in a terminal, kept by
ControlPersist), and say so when it is not up.  Opening it from a notebook
is a stage 3/5 question.

## 8. Versions and upgrades

*Superseded (2026-10-23 on, notes sections 33-49):* kernels are matched by
the **fingerprint of the kernel-side code** (`cubevis/_fingerprint.py`),
not by version; releases carry theirs in the PyPI description; an
environment with other kernel-side code is replaced by one setup makes
for the matching release (never upgraded in place).  The text below is
the original proposal.

`check` compares the local cubevis with each environment's (one command
on any node of the network). On a difference it does not change the
remote side; it prints what to run there and writes it as a script beside
the environment's state:

```
# on node140 (or any node of cv):
bash ~/cubevis-upgrade.sh
# which is:
source /home/jo/miniforge3/etc/profile.d/conda.sh && conda activate cubevis
python -m pip install "cubevis[visplot]==1.0.97"
```

`setup upgrade` can copy that script to the node; running it is the
user's step. Downgrades are the same with an older version.  The commands
follow how cubevis was installed there (`cubevis_via`, detected by
`node-here`): a conda package -> the environment's `tool`; pip -> `<python>
-m pip install -U "cubevis[visplot]==V"`; uv -> `uv pip install --python
<python> ...`; a checkout -> update that checkout (setup names the
directory; no package command); a VCS URL -> pip from that URL; unknown ->
say so.  pip-installed cubevis in a conda environment is the common case
and is upgraded with pip.

Open (Darrell, 2026-10-21): changing an environment while a kernel runs in
it can break that kernel.  Setup will at least say so -- before printing
upgrade commands, it lists the sessions it knows of using that
environment (this computer's records; other computers' are not visible).
Whether to go further -- a lock that cubevis holds on an environment while
kernels use it, which upgrades respect -- is a slippery slope (who
releases it after a crash; other installers ignore it) and is not planned.

## 9. Health and diagnostics

*As built:* `setup HOST` checks each step as it goes (logins, the
environment's fingerprint, the launcher started once); `status` lists
networks, nodes, environments, kernels and this computer's sessions
(running or left over, section 59); `diagnose HOST [--full]` times the
route, logins and Python's start and compares with what was recorded.
visplot checks the fingerprint at connect and watches the kernel
(section 56).  No `Session.check()` yet (stage 3).

`Session.check()` and `setup check` share one checker, returning
structured results (and printing PASS/FAIL lines in setup):

1. the generated files and wrapper exist; the node is known and not
   flagged;
2. each hop: the shared connection is up, or a login works (stored
   password, or key) -- the wrapper's `--explain` gives the detail;
3. the environment's Python runs on the node and imports cubevis; the
   versions match (or a note);
4. for a started session: the kernel answers, round-trip time, the
   remote host name.

Failures update the node's or environment's `status` / `last_error`.

## 10. Detach and reattach (later stage)

*2026-11-04:* two different things.  **Scenario A** -- the same Python
and browser carry on after the laptop changes networks -- needs no
reattach, only a plotter that survives its ssh connections being
replaced; tried on zuul06, it hangs today (sshpyk reconnects with a
blocking call on the event loop; notes section 59).  **Reattach from a
new Python** is what this section describes; the session records
(`hosts/<id>/local.json` `sessions`, section 59) hold what it needs.

sshpyk keeps a `persistent_file` per kernel and can reattach with
`AsyncKernelManager(kernel_name=..., existing=...)`;
`cubevis/remote/_persistence.py` already records such kernels by label.
The session record (section 3) is that label plus node and kernel. After
the laptop moves networks the ssh connections are gone but the remote
kernel can live on: `Session.attach(id)` logs in again (the wrapper) and
reattaches. Needs: `persistent=True` launches, the session record kept on
`detach()`, and a visplot plotter that can re-bind to a reattached kernel.

## 11. Bootstrap

The local half of the bash script becomes a short bash bootstrap,
published with each release (no checkout): find or install Miniforge
(no `conda init`), create the `cubevis` environment, `pip install
"cubevis[visplot]==<release>" sshpyk`, write `~/.config/cubevis/activate`,
then run `python -m cubevis.setup`. Someone with a suitable Python
already just does the pip install.

## 12. Open questions

*Proposed 2026-11-04 (Darrell to confirm):* one kernel per plotter, as
today, behind the Session interface; start fresh rather than import the
bash setup's state; networks without a shared filesystem deferred.

* Several plotters in one Python session: one kernel with a worker each
  (needs a look at how `RemoteReductionContext` spawns its worker), or a
  kernel each as today?
* ~~Name the user sees~~: settled 2026-10-23 (section 7c, 4a): kernels,
  named by the user, are what the user sees and chooses; environments are
  setup's business.
* Networks without a shared filesystem: an environment per node (allowed
  by `shared_fs: false`), set up node by node.
* The bash setup's testers' state (`~/.config/cubevis/hosts/*.conf`):
  import it once, or start fresh.

## 13. Stages

Each stage is one delivery (zip on the then-current main), with tests.

1. **State and generation** (`cubevis/setup/state.py`, `sshgen.py`, data
   files moved into the package). Unit tests: schema, atomic save,
   migration hook, flagging, ssh config/rules output (checked with
   `ssh -G`), wrapper `--explain` against generated files. Wrapper fix
   found while verifying section 5: when its own login fails it prints a
   gpg hint whatever the cause (here the host name did not resolve); keep
   the throwaway login's stderr and show its last line, and give the gpg
   hint only when the password lookup itself failed.
2. **`python -m cubevis.setup`**: 2a (done): `ui.py`, this computer,
   networks, nodes, logins, inside ranges, `status`, `check`.  2b
   (revised 2026-10-20, section 7b): (i) the file layout, locking and
   migration, `cm/` on local disk; (ii) environment records (kinds,
   hosts) and the node-side command; (iii) the GUI side reading
   `remote/` files, `--inside-here`, `CUBEVIS_ROUTE_<net>`; (iv) versions
   and upgrade scripts, the node query, `prune`, the final kernel + plot
   test.  pexpect-driven tests on the ssh test rig, including two
   "hosts" sharing one config directory.
   **Revised 2026-10-23 (section 7c)**: parts i-iii done; instead of (iv),
   2c in this order: (1) the kernel-side fingerprint (declared module
   list, hash, import-tracing test, `envcheck` reporting it) and the
   mismatch override; (2) `setup HOST` as the single path, with clusters
   and kernels, `node-here` and the node files removed, the discovery
   script (also runnable by hand); (3) setup's own environments: location
   shown, detached resumable creation, reuse by marker, `--cleanup HOST`;
   (4) the ssh-configuration adoption with the login test, `diagnose
   HOST`, the `--2fa` flag.  Then 2d: ~~`--sync-checkout`~~ (built, then
   removed 2026-11-02), ~~`prune`, `setup --local`, the final kernel + plot
   test~~ (dropped 2026-11-02: `status`/`diagnose`/`setup HOST` cover
   what is gone; nothing needs local kernels; setup already runs each
   kernel's launcher and compares fingerprints).  (1) and (2) done
   2026-10-23 (`hrs_h8_consolidation_prep.md` sections 33-35), (3)
   2026-10-28 (section 43), (4) 2026-10-31 (section 45); of 2d,
   `--sync-checkout` and `--wheel` 2026-10-31 (section 46).  **Wrapping
   up setup** (agreed 2026-11-02, notes section 51 on): (a) the open
   decisions settled and small fixes (section 51), `--pythonhome` for
   Python's slow start on autofs (section 52); (b) the ssh records --
   options stored per host with changes reported, each jump host its own
   entry, setup's own `known_hosts` (`accept-new` for kernels, so a
   cluster's node never visited still works; a changed key refused),
   `BatchMode yes` (section 55); (c) a
   dead worker reported instead of waited for (section 56: the
   supervisor races requests against the worker's exit, the plotter
   watches the kernel's liveness and heartbeat).  Setup's wrap-up done
   2026-11-02.  Parked 2026-11-04 (section 59: session records, the quick
   tests in GitHub Actions); next, Scenario A before stage 3
   (`hrs_handoff_2026-11-04_sessions.md`).
3. **Session**: `cubevis/remote/session.py`, in-memory kernel spec,
   `RemoteReductionContext` factory, `VisibilityPlotter(session=)`,
   `check()`. Tests: local kernel; the rig with two nodes from one
   environment at once, from two Python processes.
4. **Bootstrap and docs**: the bash bootstrap; `00_setup.md`, demos with
   `--session` / `--node`; remove `setup/` (bash) and its references.
5. **Detach / reattach** (section 10), when wanted.
