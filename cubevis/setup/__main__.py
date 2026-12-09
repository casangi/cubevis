"""``python -m cubevis.setup``: set up remote kernels for cubevis.

    python -m cubevis.setup HOST                  make kernels work on HOST (the computer
                                                  your data is on); again: check them
    python -m cubevis.setup HOST --kernel NAME    add a kernel on HOST (its environment, working
                                                  directory and variables are asked), or
                                                  change one there; a host set up before
                                                  offers another kernel at the end too
    python -m cubevis.setup kernel NAME --forget  forget a kernel (its Jupyter kernels too)
    python -m cubevis.setup kernel NAME [--workdir DIR] [--env VARS] [--environment ENV]
                                                  change one kernel: its working directory,
                                                  variables ('none' for none) or environment
                                                  (asked, without options); its launcher is
                                                  written again and run once
    python -m cubevis.setup HOST --devel          kernels on HOST run this checkout's code: a
                                                  wheel built here, installed in this computer's
                                                  development environment there (made once,
                                                  then updated in place)
    python -m cubevis.setup HOST --2fa            HOST's login asks for a second factor
    python -m cubevis.setup HOST --pythonhome     HOST's kernels set PYTHONHOME (Python
                                                  starts slowly there: autofs)
    python -m cubevis.setup diagnose HOST [--full] how ssh reaches HOST, side by side with
                                                  setup's configuration; change nothing
    python -m cubevis.setup                       the same, asking for the host
    python -m cubevis.setup status                what is set up
    python -m cubevis.setup status NAME           one kernel (by its name or its Jupyter
                                                  kernel's) or environment: all its names,
                                                  where its conda environment is on the node
                                                  and how to change it yourself
    python -m cubevis.setup check [NAME]          test logins and kernels; change nothing
    python -m cubevis.setup update-data [HOST]    the newest CASA data in the environments setup
                                                  gave a copy of it (on HOST; without it,
                                                  everywhere); then offers this computer's too
                                                  (--local: yes, --no-local: no; update-data
                                                  local: only this computer's)
    python -m cubevis.setup network NAME          go through a network's logins again
    python -m cubevis.setup network NAME --inside-here
                                                  go directly from where this computer is
    python -m cubevis.setup jupyter KERNEL [NODE] a Jupyter kernel for it, for
                                                  VisibilityPlotter(kernel_name=...) until
                                                  sessions (stage 3) start kernels themselves:
                                                  cubevis-KERNEL (its usual node), or
                                                  cubevis-KERNEL-NODE (on NODE)

Remote session design, section 7c: the user names a host; networks (the
route to it), clusters and launchers are setup's own bookkeeping
(``hostsetup``).

Everything it keeps is in ``~/.config/cubevis`` (``$XDG_CONFIG_HOME``), which
may be shared by several computers: ``state.json`` (networks, clusters,
nodes, environments, kernels: shared), and per computer in ``hosts/<id>/``:
``local.json``, the generated ``ssh/config`` and ``ssh/rules``, the wrapper
in ``bin/``, ``changes.log`` (every change) and ``setup.log`` (every
command).  ssh's connection sockets are on local disk
(``/tmp/cubevis-<uid>``).  On the nodes it writes only the kernels'
launchers (``~/.config/cubevis/launch/<id>/``), its own environments (with
their jobs and logs in ``~/.config/cubevis/make/``), and -- with ``--devel``
-- a wheel of this checkout (``~/.config/cubevis/wheels/``) installed in this
computer's development environment there.
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Optional

from . import host_id, sshgen, state as S
from . import jupyterspec as J
from .hostsetup import check_kernel, cmd_cleanup, cmd_host, rtilde
from .steps import Ctx, last_line, local_steps, network_steps
from .ui import UI, Quit, tilde

COMMANDS = ("status", "check", "network", "jupyter", "diagnose", "kernel", "update-data")


# ==========================================================================
# Commands
# ==========================================================================

def _env_data(e: dict) -> str:
    """CASA's data of setup's in environment record *e*, for ``status``."""
    from . import capabilities as _caps
    from .launcher import env_casa_data
    d = env_casa_data(e)
    if d:
        vers = _caps.describe_versions(d.get("versions"))
        return (f"CASA's data: setup's copy ({vers or 'version not known'}"
                + (f", from {str(d['at'])[:10]}" if d.get("at") else "") + "), ")
    if e.get("casa_site_config"):
        return "CASA's data: the casadata package (old; update-data replaces it), "
    return ""


def cmd_status(c: Ctx) -> int:
    ui, st = c.ui, c.st
    from . import capabilities as _caps
    ui.heading(f"cubevis setup in {tilde(S.state_path().parent)}")
    loc = st.local
    ui._p(f"    {'computer':<10} {host_id()} ({tilde(S.host_state_path().parent)})")
    for k in ("python", "store"):
        ui._p(f"    {k:<10} {loc.get(k) or '-'}")
    from . import localdata as _ld
    ui._p(f"    {'casa data':<10} {_ld.describe(_ld.report())}")
    from . import inside as _in
    if not st.networks():
        ui._p("    nothing set up yet: python -m cubevis.setup HOST")
    envs_ = st.section("environments")
    for name, net in sorted(st.networks().items()):
        lg = net.get("login")
        ui._p("")
        ui._p(f"    network {name}" + (f" ({net['domain']})" if net.get("domain") else "") + ": "
              + (f"through {lg['user']}@{lg['host']}"
                 f"{':' + str(lg['port']) if lg['port'] != 22 else ''} ({lg['alias']})"
                 if lg else "direct")
              + (", login asks for a second factor" if (lg or {}).get("twofactor") else "")
              + (", nodes ask for a second factor" if net.get("twofactor") else ""))
        r = net.get("inside")
        if r:
            r = S.collapse_ranges(r)
        forced, why = _in.override(name)
        if lg and forced is not None:
            ui._p(f"      {why} is set here: {'direct' if forced else 'through the login host'}, "
                  "whatever the ranges")
        elif lg and why:
            ui._p(f"      {why}")
        if lg:
            if r and forced is not None:
                ui._p(f"      inside {', '.join(r)}")
            elif r:
                now = _in.decide(_in.network_hosts(net, st.nodes(name)), r)[0]
                ui._p(f"      inside {', '.join(r)} -- this computer is "
                      f"{'inside: direct' if now else 'outside: through the login host'}")
            else:
                ui._p("      inside ranges: " + ("not decided" if r is None else "none"))
        for cl, cr in sorted(st.section("clusters").items()):
            if cr.get("network") == name:
                members = sorted(k for k, v in st.nodes(name).items() if v.get("cluster") == cl)
                ui._p(f"      cluster {cl}: nodes {cr['pattern']}"
                      + (f" (set up: {', '.join(members)})" if members else ""))
                if "workdir" in cr or "env" in cr:
                    home = next((v.get("home") for v in st.nodes(name).values() if v.get("home")), None)
                    ui._p(f"        new kernels start from: directory "
                          f"{rtilde(cr.get('workdir'), home) if cr.get('workdir') else '~'}"
                          + (", sets " + ", ".join(sorted(cr["env"])) if cr.get("env") else ""))
        for n, node in sorted(st.nodes(name).items()):
            flag = node.get("status") or "-"
            if flag == "flagged":
                flag += f" ({node.get('last_error')})"
            ui._p(f"      node {n}: {node['hostname']}"
                  + (f":{node['port']}" if node.get("port") else "")
                  + f" as {net['user']}, ssh {node['alias']}"
                  + (f", cluster {node['cluster']}" if node.get("cluster") else "")
                  + f", {flag}"
                  + (f", checked {node['last_checked']}" if node.get("last_checked") else ""))
        for en, e in sorted(envs_.items()):
            if e.get("network") != name:
                continue
            where = (f"cluster {e['cluster']}" if e.get("cluster") else
                     "every node" if e.get("hosts") == "all" else ", ".join(e.get("hosts") or []))
            state_ = "ok" if e.get("status") == "ok" else f"{e.get('status')} ({e.get('last_error')})"
            ui._p(f"      environment {en}: {e.get('kind')} {e.get('python')} on {where}, "
                  + ("setup's development environment, " if (e.get("marker") or {}).get("devel")
                     else "made by setup, " if e.get("marker") else "")
                  + (f"cubevis {e['cubevis']}, " if e.get("cubevis") else "")
                  + (f"runs {_caps.describe({'visplot': e.get('visplot'), 'iclean': e.get('iclean')})}, "
                     if e.get("visplot") is not None or e.get("iclean") is not None else "")
                  + _env_data(e) + state_)
            users = sorted(kn for kn, k in st.section("kernels").items()
                           if k.get("environment") == en)
            ui._p("        used by " + (("kernel" + ("s " if len(users) > 1 else " ")
                                         + ", ".join(users)) if users else "no kernel")
                  + f" (python -m cubevis.setup status {users[0] if users else en}: its names)")
        for kn, k in sorted(st.section("kernels").items()):
            e = envs_.get(k.get("environment")) or {}
            if e.get("network") != name:
                continue
            home = None
            for nn in st.nodes(name).values():
                home = home or nn.get("home")
            state_ = "ok" if k.get("status") == "ok" else f"{k.get('status')} ({k.get('last_error')})"
            ui._p(f"      kernel {kn}: environment "
                  + (rtilde(e.get("prefix"), home) if e.get("prefix") else str(k.get("environment")))
                  + ", starts in "
                  f"{rtilde(k.get('workdir'), home) if k.get('workdir') else '~'}"
                  + (", sets " + ", ".join(sorted(k["env"])) if k.get("env") else "")
                  + (", sets PYTHONHOME" if k.get("pythonhome") else "")
                  + f", {state_}"
                  + (f" (on {k['checked_on']}, {k['last_checked']})" if k.get("checked_on") else ""))
            caps = k.get("capabilities")
            ui._p(f"        runs {_caps.describe(caps)}"
                  + (f"; CASA's data {_caps.describe_data(k.get('casa_data'))}"
                     if (caps or {}).get("iclean") else ""))
            specs = J.specs_for(st, kn)
            if specs:
                for jn, jnode in specs:
                    shown = kn if jn == J.jupyter_name(kn) else jn
                    for app in _caps.APPS:
                        if caps is None or caps.get(app):
                            ui._p(f"        {app}(..., " + ("backend=\"remote\", " if app == "visplot" else "")
                                  + f"kernel_name=\"{shown}\")   runs it on {jnode}")
            else:
                ui._p(f"        no Jupyter kernel for it here: python -m cubevis.setup "
                      f"jupyter {kn}")
    if st.section("sessions"):
        from . import sessions as _sessions
        ui._p("")
        ui._p("    remote sessions started on this computer:")
        for sid, rec, live in _sessions.listing(st):
            ui._p("      " + _sessions.describe(sid, rec, live))
    from .hostsetup import describe_change
    ch = sshgen.changes(st)
    if ch:
        ui._p("")
        ui._p("    your ssh configuration changed since setup recorded it (setup's keeps the "
              "recorded; python -m cubevis.setup HOST, or network NAME, asks to take it over):")
        for x in ch:
            ui._p("      " + describe_change(x))
    ui._p("")
    ui._p(f"    ssh config  {tilde(sshgen.config_path())}")
    ui._p(f"    wrapper     {tilde(sshgen.wrapper_path())}")
    ui._p(f"    changes     {tilde(ui.changes_path)}")
    ui._p(f"    sockets     {sshgen.cm_dir()}")
    old = sshgen.old_layout_files()
    if old:
        ui._p("    not used any more (earlier layout): " + ", ".join(tilde(p) for p in old))
    return 0


# --------------------------------------------------------------------------
# status NAME: one kernel's (or environment's) names, in one place
# --------------------------------------------------------------------------

def _node_home(st, e: dict, node: Optional[str] = None) -> Optional[str]:
    nodes = st.nodes(e.get("network")) if e.get("network") else st.nodes()
    if node and node in nodes and nodes[node].get("home"):
        return nodes[node]["home"]
    return next((v.get("home") for v in nodes.values() if v.get("home")), None)


def _where(st, e: dict) -> str:
    if e.get("cluster"):
        return f"cluster {e['cluster']}"
    hosts = e.get("hosts") or []
    return ("node " + ", ".join(hosts)) if hosts and hosts != "all" else f"network {e.get('network')}"


def _kind_of_environment(e: dict) -> str:
    from .hostsetup import is_devel
    m = e.get("marker")
    if is_devel(m):
        who = (m.get("setup") or {}).get("host")
        return ("setup's development environment" + (f" of {who}" if who else "")
                + " (--devel): setup replaces cubevis in it at each setup HOST --devel")
    if isinstance(m, dict) and m.get("schema") == 1:
        return (f"setup's own, for cubevis {m.get('version')}: shared by every kernel with "
                "that code, and kept as made")
    return "yours (setup never installs into it)"


def _environment_lines(ui, st, en: str, e: dict, node: Optional[str]) -> None:
    import posixpath
    prefix = e.get("prefix")
    m = e.get("marker") if isinstance(e.get("marker"), dict) else {}
    tool = posixpath.basename(m.get("tool") or e.get("tool") or "") or "conda"
    ui._p(f"    environment    {prefix or e.get('python')}  (on {_where(st, e)})")
    if prefix:
        ui._p(f"      conda name   {posixpath.basename(prefix.rstrip('/'))}  "
              f"(what {tool} env list shows)")
    ui._p(f"      what it is   {_kind_of_environment(e)}")
    v = e.get("cubevis")
    ui._p(f"      holds        cubevis {v or '-'}"
          + (f", Python {e['python_version']}" if e.get("python_version") else "")
          + (f", kernel-side code {e['fingerprint']}" if e.get("fingerprint") else "")
          + (f" (checked on {e['checked_on']})" if e.get("checked_on") else ""))
    data = _env_data(e)
    if data:
        ui._p(f"      casa data    {data.split(': ', 1)[1].rstrip(', ')}"
              + (f" in {rtilde(m['casa_data']['dir'], _node_home(st, e, node))}"
                 if (m.get("casa_data") or {}).get("dir") else "")
              + ("; python -m cubevis.setup update-data HOST updates it" if m.get("casa_data") else ""))
    ui._p(f"      setup's name {en}  (python -m cubevis.setup kernel K --environment {en})")
    if prefix:
        ui._p(f"      to change it, on {node or 'the node'}:  {tool} activate {prefix}")
        ui._p(f"                   or, without activating:  {prefix}/bin/python "
              "-m pip install ...")
        if m.get("schema") == 1 and not m.get("devel"):
            ui._p("                   (a change there reaches every kernel that uses it, on every "
                  "computer; if it changes the kernel-side code, setup and visplot flag them)")


def cmd_status_one(c: Ctx, name: str) -> int:
    """``status NAME``: kernel *NAME* -- setup's name, or the name of its
    Jupyter kernel -- with every name it goes by: what to pass as
    ``kernel_name=``, its Jupyter kernels, its environment on the node
    (directory, conda name, what it is, setup's name for it, how to
    activate it).  Or environment *NAME* (its directory, conda name or
    setup's name) and the kernels that use it."""
    ui, st = c.ui, c.st
    kernels, envs_ = st.section("kernels"), st.section("environments")
    kn = name if name in kernels else None
    if kn is None and name.startswith("cubevis-"):
        for cand in sorted(kernels, key=len, reverse=True):
            if any(jn == name for jn, _n in J.specs_for(st, cand)) or name in (
                    J.jupyter_name(cand),) or name.startswith(J.jupyter_name(cand) + "-"):
                kn = cand
                break
    if kn is not None:
        k = kernels[kn]
        en = k.get("environment")
        e = envs_.get(en) or {}
        node = k.get("checked_on")
        home = _node_home(st, e, node)
        ui.heading(f"Kernel {kn}")
        ui._p(f"    use it as      kernel_name=\"{kn}\"   (visplot, iclean, and "
              "CUBEVIS_TEST_KERNEL)")
        specs = J.specs_for(st, kn)
        for jn, jnode in specs:
            ui._p(f"    Jupyter kernel {jn}   (\"cubevis {kn} on {jnode}\" in Jupyter's menus; "
                  "what jupyter_client takes)")
        if not specs:
            ui._p(f"    Jupyter kernel none here yet: python -m cubevis.setup jupyter {kn} "
                  f"makes {J.jupyter_name(kn)}")
        ui._p(f"    runs on        {_where(st, e)}" + (f", last on {node}" if node else ""))
        ui._p(f"    starts in      {rtilde(k.get('workdir'), home) if k.get('workdir') else '~'}"
              + ("; sets " + " ".join(f"{a}={b}" for a, b in sorted(k['env'].items()))
                 if k.get("env") else ""))
        if k.get("launcher"):
            ui._p(f"    launcher       {rtilde(k['launcher'], home)} (on the node)")
        if k.get("devel_of"):
            ui._p(f"    devel twin of  kernel {k['devel_of']} (setup HOST --devel)")
        twins = sorted(t for t, v in kernels.items() if v.get("devel_of") == kn)
        if twins:
            ui._p(f"    devel kernel   {', '.join(twins)} (this checkout's code, --devel)")
        if (k.get("capabilities") or {}).get("iclean"):
            from . import capabilities as _caps
            ui._p(f"    casa data      {_caps.describe_data(k.get('casa_data'), home)}"
                  + (" (setup's copy)" if (k.get("casa_data") or {}).get("setup_copy") else ""))
        state_ = k.get("status") or "-"
        ui._p(f"    status         {state_}" + (f" ({k.get('last_error')})"
                                                if state_ != "ok" and k.get("last_error") else "")
              + (f", checked {k['last_checked']}" if k.get("last_checked") else ""))
        if e:
            _environment_lines(ui, st, en, e, node)
            others = sorted(o for o, v in kernels.items() if v.get("environment") == en and o != kn)
            if others:
                ui._p(f"      also used by kernel{'s' if len(others) > 1 else ''} "
                      + ", ".join(others))
        else:
            ui._p(f"    environment    {en} (not recorded: python -m cubevis.setup kernel {kn} "
                  "--environment ENV)")
        return 0
    import posixpath
    hits = [en for en, e in sorted(envs_.items())
            if name in (en, e.get("prefix"), posixpath.basename((e.get("prefix") or "").rstrip("/")))]
    if hits:
        for en in hits:
            e = envs_[en]
            ui.heading(f"Environment {posixpath.basename((e.get('prefix') or en).rstrip('/'))}")
            _environment_lines(ui, st, en, e, None)
            users = sorted(o for o, v in kernels.items() if v.get("environment") == en)
            ui._p("    kernels        " + (", ".join(users) if users else "none"))
        return 0
    ui.fail(f"no kernel or environment {name!r} here"
            + (f"; kernels: {', '.join(sorted(kernels))}" if kernels else "")
            + " (python -m cubevis.setup status lists everything)")
    return 1


def cmd_check(c: Ctx, target: Optional[str]) -> int:
    ui, st = c.ui, c.st
    ui.heading("cubevis setup: checking (nothing is changed but the status of what is checked)")
    local_steps(c)
    kernels = sorted(st.section("kernels"))
    if target and target in st.section("kernels"):
        kernels = [target]
        net = st.kernel_network(target)
        network_steps(c, net)
    elif target and (st.find_node(target) or target in st.section("clusters")):
        nodes = ([st.find_node(target)] if st.find_node(target) else
                 sorted(k for k, v in st.nodes().items() if v.get("cluster") == target))
        net = st.nodes()[nodes[0]]["network"] if nodes else st.section("clusters")[target]["network"]
        network_steps(c, net, nodes)
        kernels = [k for k in kernels if any(k in st.kernels_on(n) for n in nodes)]
    elif target:
        st.get("networks", target)
        network_steps(c, target)
        kernels = [k for k in kernels if st.kernel_network(k) == target]
    else:
        for name in sorted(st.networks()):
            network_steps(c, name)
    for k in kernels:
        if not check_kernel(c, k):
            ui.failed += 1
    S.save(st)
    ui._p()
    if ui.failed:
        ui.fail(f"{ui.failed} check(s) failed")
        return 1
    ui.ok("all checks passed")
    return 0


def cmd_network(c: Ctx, name: str) -> int:
    c.st.get("networks", name)
    if not local_steps(c):
        return 1
    from .hostsetup import adopt_step
    adopt_step(c, name)
    return 0 if network_steps(c, name) else 1


def cmd_inside_here(c: Ctx, name: str) -> int:
    """``network NAME --inside-here``: add where this computer is now to the
    network's inside ranges -- only after a direct connection to a node,
    without the login host, has worked from here (at setup time; nothing
    is probed when kernels start)."""
    from . import discover as _disc, inside as _in
    ui, st = c.ui, c.st
    net = st.get("networks", name)
    if not local_steps(c):
        return 1
    ui.heading(f"Inside {name}, from here")
    if not net.get("login"):
        ui.ok(f"{name} has no login host: its nodes are always reached directly")
        return 0
    nodes = _in.network_hosts(net, st.nodes(name))
    names = {st.nodes()[n]["hostname"]: n for n in st.nodes(name)}
    if not nodes:
        ui.fail(f"{name} has no nodes yet")
        return 1
    host = nodes[0]
    addrs = _in.resolve(host)
    if not addrs:
        ui.fail(f"{host} does not resolve here: from here, {name} needs its login host. "
                "Nothing recorded.")
        return 1
    src = _in.route_source(addrs[0])
    ranges = net.get("inside") or []
    if src and _in.in_ranges(src, ranges):
        ui.ok(f"this computer ({src}) is inside {', '.join(ranges)} already")
        return 0
    node = names[host]
    ui.say(f"Trying {node} ({host}) directly, without the login host ...")
    r = c.ssh(st.nodes()[node]["alias"], opts=("-o", "ProxyJump=none"))
    if r.returncode != 0:
        ui.fail(f"no direct connection from here ({last_line(c.last_out) or 'ssh exit ' + str(r.returncode)}): "
                f"from here, {name} needs its login host. Nothing recorded.")
        return 1
    ui.ok(f"{node} answers directly from here ({src})")
    import ipaddress
    default = f"{src}/32" if src and ":" not in src else f"{src}/128"
    for iface in _disc.interfaces():
        if ipaddress.ip_address(src) in ipaddress.ip_interface(iface).network:
            default = str(ipaddress.ip_interface(iface).network)
            break
    ui.say(f"This computer reaches {name} from {src}. Recording a range makes every "
           "connection from it go directly; a narrower one is safer when the same network "
           "also has guests (they would need the login host).")
    while True:
        text = ui.ask("Range to add", default, key="inside_here")
        try:
            new = S.normalize_ranges([text])
            break
        except S.StateError as exc:
            ui.note(str(exc))
            if ui.yes:
                return 1
    net["inside"] = S.collapse_ranges(ranges + [r_ for r_ in new if r_ not in ranges])
    ui.record_change("added inside range", f"{name}: {', '.join(new)}")
    c.save()
    return 0


def cmd_jupyter(c: Ctx, kernel: str, node: Optional[str]) -> int:
    """``setup jupyter KERNEL [NODE]``: the Jupyter kernel for a setup kernel
    (``jupyterspec``): ``cubevis-KERNEL`` on its usual node -- ``setup HOST``
    makes that one too -- or ``cubevis-KERNEL-NODE`` on another node of its
    cluster, alongside."""
    ui, st = c.ui, c.st
    k = st.get("kernels", kernel)
    # What cannot work is said before anything is installed or asked.
    if node and not (st.find_node(node) or st.cluster_for(node)):
        ui.fail(f"{node} is not a node setup knows, nor one of a cluster's: "
                f"python -m cubevis.setup {node} first")
        return 1
    if not k.get("launcher"):
        ui.fail(f"kernel {kernel} has no launcher yet: python -m cubevis.setup HOST --kernel {kernel}")
        return 1
    if k.get("status") != "ok":
        ui.note(f"kernel {kernel} is {k.get('status')} ({k.get('last_error')}); "
                f"python -m cubevis.setup check {kernel} says whether it works now")
    if not local_steps(c):
        return 1
    name = J.make(c, kernel, node)
    if not name:
        return 1
    where = node or J.default_node(st, kernel)
    ui.ok(f"Jupyter kernel {name}: kernel {kernel} on {where}")
    ui.say("For example, with a measurement set in the kernel's working directory there:")
    J.show_use(ui, kernel if not node else name)
    if not node:
        ui.say(f"On another node of it, alongside this one: python -m cubevis.setup jupyter "
               f"{kernel} NODE makes cubevis-{kernel}-NODE.")
    return 0


def cmd_walk(c: Ctx) -> int:
    ui, st = c.ui, c.st
    ui.heading("cubevis setup")
    ui.say("This makes cubevis kernels work on the computers your data is on: how to log in "
           "to them from here (through a login host when there is one, with a stored password "
           "where a host asks for one), which Python environment there runs the kernels, and "
           "where they start. It asks before each change; everything it keeps is in "
           f"{tilde(S.state_path().parent)}, and every change is listed in "
           f"{tilde(ui.changes_path)}. Enter accepts the answer in [brackets].")
    rc = 0
    while True:
        if st.section("kernels"):
            ui.heading("Kernels")
            for kn, k in sorted(st.section("kernels").items()):
                e = st.section("environments").get(k.get("environment")) or {}
                where = e.get("cluster") or ", ".join(e.get("hosts") or []) or e.get("network")
                ui._p(f"    {kn}: on {where}, {k.get('status')}")
        host = ui.ask("The host your data is on (as you would ssh to it; empty: done)", "",
                      key="host").strip()
        if not host:
            return rc
        rc = cmd_host(c, host) or rc
        if ui.yes or "host" in ui.answers:
            return rc


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    p = argparse.ArgumentParser(
        prog="python -m cubevis.setup",
        description="Set up cubevis kernels on the computers your data is on.\n\n"
                    + __doc__.split('"""')[0].split("\nRemote session design")[0]
                    .split("\n", 1)[1].rstrip(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Anything that is not a command is a host: python -m cubevis.setup HOST "
               "[--kernel NAME]. Without one, setup asks for it.")
    p.add_argument("--yes", action="store_true", help="take every default (for tests)")
    p.add_argument("--redo", action="store_true", help="ask again even for steps that pass")
    p.add_argument("--answer", action="append", default=[], metavar="KEY=VALUE",
                   help="pre-fill one question (for scripts and tests)")
    p.add_argument("--kernel", metavar="NAME", help="with HOST: add or change this kernel there")
    p.add_argument("--cleanup", action="store_true",
                   help="with HOST: remove environments setup made there (nothing else)")
    p.add_argument("--devel", action="store_true",
                   help="with HOST: its kernels run this checkout's code -- a wheel built here, "
                        "installed in this computer's development environment there")
    p.add_argument("--2fa", dest="twofactor", action="store_const", const=True,
                   help="with HOST: its login asks for a second factor (a code, a push)")
    p.add_argument("--no-2fa", dest="twofactor", action="store_const", const=False,
                   help="with HOST: its login does not ask for a second factor")
    p.add_argument("--pythonhome", dest="pythonhome", action="store_const", const=True,
                   help="with HOST: its kernels (or --kernel NAME) set PYTHONHOME, so that "
                        "Python does not search for its installation (slow on autofs)")
    p.add_argument("--no-pythonhome", dest="pythonhome", action="store_const", const=False,
                   help="with HOST: its kernels (or --kernel NAME) do not set PYTHONHOME")
    sub = p.add_subparsers(dest="cmd")
    ph = sub.add_parser("host", help="make kernels work on HOST (the default command)")
    ph.add_argument("host")
    ph.add_argument("--kernel", dest="kernel_after", metavar="NAME",
                    help="add or change this kernel there")
    ph.add_argument("--cleanup", dest="cleanup_after", action="store_true",
                    help="remove environments setup made there (nothing else)")
    ph.add_argument("--devel", dest="devel_after", action="store_true",
                    help="its kernels run this checkout's code: a wheel built here, installed "
                         "in this computer's development environment there (made once, then "
                         "updated in place)")
    ph.add_argument("--2fa", dest="twofactor_after", action="store_const", const=True,
                    help="its login asks for a second factor: no stored password; you log in "
                         "in a terminal and the connection is shared")
    ph.add_argument("--no-2fa", dest="twofactor_after", action="store_const", const=False,
                    help="its login does not ask for a second factor (any more)")
    ph.add_argument("--pythonhome", dest="pythonhome_after", action="store_const", const=True,
                    help="its kernels (or --kernel NAME) set PYTHONHOME: Python skips the "
                         "search for its installation (slow on autofs)")
    ph.add_argument("--no-pythonhome", dest="pythonhome_after", action="store_const",
                    const=False, help="its kernels (or --kernel NAME) do not set PYTHONHOME")
    pst = sub.add_parser("status", help="what is set up; with NAME, one kernel or environment "
                                        "and all its names")
    pst.add_argument("name", nargs="?", metavar="NAME",
                     help="a kernel (setup's name or its Jupyter kernel's) or an environment "
                          "(its directory, conda name or setup's name for it)")
    pd = sub.add_parser("diagnose", help="how ssh reaches HOST, next to setup's configuration; "
                                         "one login attempt, nothing changed")
    pd.add_argument("dhost", metavar="host")
    pd.add_argument("--full", action="store_true",
                    help="also time Python's start where the kernels already set PYTHONHOME "
                         "(up to a minute on a slow filesystem)")
    pc = sub.add_parser("check", help="test logins and kernels; change nothing")
    pc.add_argument("target", nargs="?", help="a kernel, node, cluster or network (default: all)")
    pn = sub.add_parser("network", help="go through a network's logins and inside ranges again")
    pn.add_argument("name")
    pj = sub.add_parser("jupyter", help="a Jupyter kernel for a setup kernel, for "
                                        "VisibilityPlotter(kernel_name=...)")
    pj.add_argument("jkernel", metavar="kernel")
    pj.add_argument("node", nargs="?", help="where it runs (default: where it was last checked)")
    pk = sub.add_parser("kernel", help="change one kernel: working directory, variables, "
                                       "environment")
    pk.add_argument("kname", metavar="name")
    pk.add_argument("--workdir", metavar="DIR", help="the directory it starts in (~ is your "
                                                       "home there)")
    pk.add_argument("--env", dest="env_vars", metavar="VARS",
                    help="its variables, NAME=value separated by spaces ('none' for none)")
    pk.add_argument("--environment", metavar="ENV", help="another environment of setup's "
                                                         "(python -m cubevis.setup status)")
    pk.add_argument("--forget", action="store_true",
                    help="forget the kernel: its record and its Jupyter kernels here (its "
                         "environment on the node stays: --cleanup HOST removes setup's)")
    pu = sub.add_parser("update-data", help="the newest CASA data in setup's environments (and, "
                                            "if you want, this computer's)")
    pu.add_argument("utarget", nargs="?", metavar="HOST",
                    help="a host (default: every one where setup gave an environment CASA's "
                         "data); 'local': only this computer's")
    pu.add_argument("--local", dest="local_data", action="store_const", const=True,
                    help="update this computer's CASA data too, without asking")
    pu.add_argument("--no-local", dest="local_data", action="store_const", const=False,
                    help="leave this computer's CASA data alone, without asking")
    pn.add_argument("--inside-here", action="store_true",
                    help="add where this computer is now to the network's inside ranges, "
                         "after checking that its nodes answer directly from here")
    # Anything that is not a command (or an option) is a host.
    takes_value = {"--answer", "--kernel", "--workdir", "--env", "--environment"}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in takes_value:
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        if a not in COMMANDS and a != "host":
            argv.insert(i, "host")
        break
    a = p.parse_args(argv)
    a.kernel = getattr(a, "kernel_after", None) or a.kernel
    a.cleanup = a.cleanup or getattr(a, "cleanup_after", False)
    a.devel = a.devel or getattr(a, "devel_after", False)
    if getattr(a, "twofactor_after", None) is not None:
        a.twofactor = a.twofactor_after
    if getattr(a, "pythonhome_after", None) is not None:
        a.pythonhome = a.pythonhome_after
    if a.pythonhome is not None and (a.cmd != "host" or a.cleanup):
        p.error("--pythonhome goes with a host: python -m cubevis.setup HOST --pythonhome")
    if a.twofactor is not None and a.cmd != "host":
        p.error("--2fa goes with a host: python -m cubevis.setup HOST --2fa")
    if a.kernel and a.cmd != "host":
        p.error("--kernel goes with a host: python -m cubevis.setup HOST --kernel NAME")
    if a.cleanup and a.cmd != "host":
        p.error("--cleanup goes with a host: python -m cubevis.setup --cleanup HOST")
    if a.cleanup and a.kernel:
        p.error("--cleanup and --kernel do not go together")
    if a.devel and (a.cmd != "host" or a.cleanup):
        p.error("--devel goes with a host: python -m cubevis.setup HOST --devel")
    answers = dict(kv.split("=", 1) for kv in a.answer if "=" in kv)
    ui = UI(yes=a.yes, answers=answers)
    try:
        st = S.load()
    except S.StateError as exc:
        ui.fail(str(exc))
        return 1
    c = Ctx(ui, st, check_only=(a.cmd == "check"), redo=a.redo)
    ui.log(f"---- cubevis.setup {' '.join(argv)}")
    # gpg (pass, gpg-file) asks for its passphrase on the terminal named here.
    if sys.stdin.isatty() and "GPG_TTY" not in os.environ:
        os.environ["GPG_TTY"] = os.ttyname(0)
    try:
        if a.cmd == "status":
            return cmd_status_one(c, a.name) if a.name else cmd_status(c)
        if a.cmd == "check":
            return cmd_check(c, a.target)
        if a.cmd == "diagnose":
            from .diagnose import cmd_diagnose
            return cmd_diagnose(c, a.dhost, full=a.full)
        if a.cmd == "network":
            rc = cmd_inside_here(c, a.name) if a.inside_here else cmd_network(c, a.name)
        elif a.cmd == "update-data":
            from .hostsetup import cmd_update_data
            rc = cmd_update_data(c, a.utarget, a.local_data)
        elif a.cmd == "jupyter":
            rc = cmd_jupyter(c, a.jkernel, a.node)
        elif a.cmd == "kernel":
            from .hostsetup import cmd_kernel
            rc = cmd_kernel(c, a.kname, workdir=a.workdir, env_vars=a.env_vars,
                            environment=a.environment, forget=a.forget)
        elif a.cmd == "host":
            rc = (cmd_cleanup(c, a.host) if a.cleanup
                  else cmd_host(c, a.host, a.kernel, twofactor=a.twofactor,
                                pythonhome=a.pythonhome, devel_=a.devel))
        else:
            rc = cmd_walk(c)
        ui.show_changes()
        return rc
    except Quit:
        ui._p()
        ui.show_changes()
        return 1
    except S.StateError as exc:
        ui.fail(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
