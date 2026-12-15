"""What a kernel can run: its **capabilities** (iclean design, step 5b).

A kernel serves an application only when its environment has that
application's kernel-side requirements:

* ``visplot`` -- xarray-ms (and arcae under it) import;
* ``iclean`` -- casatasks and casatools are installed, with the gclean
  module interactive clean drives.  They are *not* imported: importing
  casatools writes a ``casa-*.log`` file into the current directory and may
  start CASA's own data updates.  The kernel's real import reports any
  failure when interactive clean starts.

and, for interactive clean, CASA's data (``casa_data``): the measures
casatools finds through casaconfig -- the site configuration
(``CASASITECONFIG``, ``/opt/casa`` or ``/home/casa``, a ``casasiteconfig``
module), then the user's ``~/.casa/config.py``, which overrides it -- or,
in an environment setup gave its own copy, that copy (``DATA_VAR``, the
hook below).  ``casaconfig.config`` alone reads that configuration without
changing anything; the probe also reports the data's versions.

``PROBE`` is run in the kernel's own context -- through its launcher, with
its working directory and variables (``launcher.test_program``) -- so what
it reports is what a kernel sees.  ``parse`` reads its line; ``require`` is
the laptop side: an application refuses a kernel that setup recorded as
lacking its capability, before connecting.  A kernel setup does not know
(not one of its own, or checked before capabilities were recorded) is
never refused here.

Standard library only (the laptop side runs before anything else is
imported).
"""
from __future__ import annotations

import json
from typing import Optional

LINE = "CUBEVIS-CAPS "

APPS = ("visplot", "iclean")
WHAT = {"visplot": "visplot", "iclean": "interactive clean"}
NEEDS = {"visplot": "xarray-ms", "iclean": "casatasks"}

# CASA's data of setup's own (notes section 85).  Setup downloads it with
# the environment's casaconfig (``DATA_PROGRAM``: casarundata and the IERS
# measures, as casaconfig's ``pull_data`` and ``measures_update`` do --
# not the PyPI casadata package, which stopped at 2025.9.22) into
# ``PREFIX/DATA_DIR``, and never updates it by itself: ``python -m
# cubevis.setup update-data`` does, when asked.  A kernel finds it through
# ``DATA_VAR``, which its launcher sets, and ``HOOK_MODULE`` (with its
# ``HOOK_PTH`` line in the environment's site-packages): when casaconfig's
# configuration is imported, the hook sets measurespath and datapath to
# that directory and turns casaconfig's auto-updates off -- whatever
# ``~/.casa/config.py`` or a site configuration says (casaconfig reads the
# user's file last, so a site configuration cannot do this).  The rest of
# the user's configuration still applies.  An empty DATA_VAR among a
# kernel's variables turns the hook off for that kernel.
DATA_DIR = "share/cubevis-casa-data"
DATA_VAR = "CUBEVIS_CASA_DATA"
HOOK_MODULE = "_cubevis_casa_data.py"
HOOK_PTH = "cubevis-casa-data.pth"
HOOK_PTH_TEXT = ('import os; os.environ.get("%s") and __import__("_cubevis_casa_data").install()\n'
                 % DATA_VAR)
HOOK_TEXT = '''\
"""Written by python -m cubevis.setup in an environment it gave its own copy
of CASA's data.  When CUBEVIS_CASA_DATA is set (a setup kernel's launcher
sets it), CASA in this Python uses that directory for its data, whatever
~/.casa/config.py or a site configuration says, and does not update it
(python -m cubevis.setup update-data does).  Nothing is imported until
casaconfig's configuration is; the rest of that configuration applies."""
import os
import sys

VAR = "CUBEVIS_CASA_DATA"


def patch(config):
    d = os.environ.get(VAR)
    if not d:
        return
    d = os.path.abspath(os.path.expanduser(d))
    config.measurespath = d
    config.datapath = [d] + [p for p in (getattr(config, "datapath", None) or []) if p != d]
    config.measures_auto_update = False
    config.data_auto_update = False
    config.cubevis_casa_data = d


class _Finder:
    """Finds casaconfig.config once, and patches it right after it ran."""

    def find_spec(self, name, path=None, target=None):
        if name != "casaconfig.config":
            return None
        try:
            sys.meta_path.remove(self)
        except ValueError:
            pass
        import importlib.util
        spec = importlib.util.find_spec(name)
        loader = getattr(spec, "loader", None)
        if loader is None or not hasattr(loader, "exec_module"):
            return spec

        class Loader:
            def create_module(self, s):
                return loader.create_module(s)

            def exec_module(self, module):
                loader.exec_module(module)
                patch(module)

        spec.loader = Loader()
        return spec


def install():
    if "casaconfig.config" in sys.modules:
        patch(sys.modules["casaconfig.config"])
    elif not any(isinstance(f, _Finder) for f in sys.meta_path):
        sys.meta_path.insert(0, _Finder())
'''

# Run by an environment's python (or this computer's, for its own data) as
# ``python -I -c DATA_PROGRAM DIR``: the newest casarundata and measures in
# DIR (made when missing), downloaded as casaconfig does; prints
# ``DATA_LINE {json}`` with what DIR then holds (``data_versions``).
DATA_LINE = "CUBEVIS-CASADATA "
DATA_PROGRAM = r'''
import json, os, sys
d = sys.argv[1]
from casaconfig import pull_data, measures_update, measures_available, get_data_info
pull_data(path=d)
try:
    newest = measures_available()
except Exception as exc:
    newest = None
    print("measures_available: %s: %s" % (type(exc).__name__, exc))
if newest:
    measures_update(path=d, version=newest[-1])
info = get_data_info(path=d) or {}
out = {}
for t in ("casarundata", "measures"):
    i = info.get(t) or {}
    out[t] = {"version": i.get("version"), "date": i.get("date")}
print("\n" + "CUBEVIS-CASADATA " + json.dumps(out))
'''

# The site configuration earlier setups wrote with the casadata package
# (before notes section 85); kernels of such an environment still get
# CASASITECONFIG until update-data gives it current data.
SITE_CONFIG_FILE = "cubevis-casasiteconfig.py"


def data_versions(out: str) -> Optional[dict]:
    """What ``DATA_PROGRAM`` printed: ``{"casarundata": {"version",
    "date"}, "measures": {...}}``, or None."""
    for line in reversed((out or "").splitlines()):
        if line.startswith(DATA_LINE):
            try:
                v = json.loads(line[len(DATA_LINE):])
            except ValueError:
                return None
            return v if isinstance(v, dict) else None
    return None


def short_version(kind: str, v: Optional[str]) -> Optional[str]:
    """``casarundata-2025.11.24-001.tar.gz`` -> ``2025.11.24-001``;
    ``WSRT_Measures_20251209-160001.ztar`` -> ``20251209-160001``."""
    if not v:
        return v
    import re
    m = re.match(r"^(?:casarundata-|WSRT_Measures_)?(.*?)(?:\.tar\.gz|\.ztar|\.tgz)?$", v)
    return m.group(1) if m else v


def describe_versions(vers: Optional[dict]) -> str:
    """``casarundata 2025.11.24-001, measures 20251209-160001`` (empty when
    nothing is known)."""
    parts = []
    for kind in ("casarundata", "measures"):
        v = ((vers or {}).get(kind) or {}).get("version")
        if v:
            parts.append(f"{kind} {short_version(kind, v)}")
    return ", ".join(parts)


# Run in the kernel's context.  Defines nothing it does not need; prints one
# line.
PROBE = r'''
def _cubevis_caps():
    import importlib.util, json, os
    import re
    caps, errors = {}, {}
    try:
        from importlib.metadata import version, requires
    except ImportError:
        version = requires = None

    def missing(extra):
        # What cubevis[extra] asks for that is not installed here (by its
        # distribution, nothing imported; cubevis[...] within it followed).
        # None when cubevis's own metadata cannot say.
        try:
            reqs = requires("cubevis") or []
        except Exception:
            return None
        todo, seen, out = [extra], set(), []
        while todo:
            ex = todo.pop()
            if ex in seen:
                continue
            seen.add(ex)
            for r in reqs:
                spec, _, marker = r.partition(";")
                if not re.search(r"""extra\s*==\s*["']%s["']""" % re.escape(ex), marker):
                    continue
                m = re.match(r"\s*([A-Za-z0-9._-]+)(\[([^\]]*)\])?", spec)
                if not m:
                    continue
                name = m.group(1)
                if name.lower() == "cubevis":
                    todo.extend(x.strip() for x in (m.group(3) or "").split(",") if x.strip())
                    continue
                try:
                    version(name)
                except Exception:
                    out.append(name)
        return out

    # visplot: its data packages (cubevis[xarray]: xarray-ms, zarr, dask,
    # distributed, datashader) installed -- xarray-ms alone was not enough
    # (Darrell, 2026-11-09: no dask, and every remote open failed) -- and
    # xarray-ms importing.
    gone = missing("xarray") if requires else None
    try:
        import xarray_ms                                    # noqa: F401
        caps["visplot"] = not gone
        if gone:
            errors["visplot"] = "not installed: %s" % ", ".join(sorted(gone))
    except BaseException as exc:
        caps["visplot"] = False
        errors["visplot"] = "%s: %s" % (type(exc).__name__, exc)
    vers = {}
    for d in ("casatasks", "casatools", "casaconfig", "casadata"):
        try:
            vers[d] = version(d) if version else None
        except Exception:
            vers[d] = None
    gclean = False
    try:
        spec = importlib.util.find_spec("casatasks")       # not imported
        for d in (spec.submodule_search_locations or []) if spec else []:
            gclean = gclean or os.path.isfile(os.path.join(d, "private", "imagerhelpers",
                                                           "_gclean.py"))
    except Exception:
        pass
    caps["iclean"] = bool(vers["casatasks"] and vers["casatools"] and gclean)
    gone = missing("casa6") if requires else None
    if caps["iclean"] and gone:
        caps["iclean"] = False
        errors["iclean"] = "not installed: %s" % ", ".join(sorted(gone))
    elif not caps["iclean"]:
        errors["iclean"] = ("casatasks is not installed" if not vers["casatasks"] else
                            "casatools is not installed" if not vers["casatools"] else
                            "casatasks has no gclean (interactive clean's imager)")
    data = None
    if caps["iclean"]:
        data = {"ready": False}
        try:
            from casaconfig import config as cfg               # reads the configuration only
            mp = cfg.measurespath
            data.update(measurespath=mp, datapath=list(cfg.datapath or []),
                        files=[f for f in getattr(cfg, "__loaded_config_files", [])[1:]],
                        site=os.environ.get("CASASITECONFIG"),
                        auto_update=bool(cfg.measures_auto_update or cfg.data_auto_update))
            errs = getattr(cfg, "__errors_encountered", {}) or {}
            if errs:
                data["errors"] = {k: str(v).strip().splitlines()[-1] for k, v in errs.items()}
            if mp is None:
                data["why"] = "no measurespath is set (a site configuration without one?)"
            elif os.path.isdir(os.path.join(mp, "geodetic")):
                data["ready"] = True
            if getattr(cfg, "cubevis_casa_data", None):
                data["setup_copy"] = cfg.cubevis_casa_data
            if mp is not None:
                try:
                    from casaconfig import get_data_info      # reads readme.txt files only
                    info = get_data_info(path=mp) or {}
                    data["versions"] = dict((t, {"version": (info.get(t) or {}).get("version"),
                                                 "date": (info.get(t) or {}).get("date")})
                                            for t in ("casarundata", "measures") if info.get(t))
                except Exception:
                    pass
            elif os.path.isdir(mp):
                data["why"] = "%s has no measures (no geodetic directory)" % mp
            else:
                data["why"] = "%s does not exist" % mp
        except BaseException as exc:
            data["why"] = "casaconfig: %s: %s" % (type(exc).__name__, exc)
    print("\nCUBEVIS-CAPS " + json.dumps({"capabilities": caps, "errors": errors,
                                          "versions": vers, "casa_data": data}))

_cubevis_caps()
'''


def parse(out: str) -> Optional[dict]:
    """The probe's report from *out*: ``capabilities`` ({app: bool}),
    ``errors`` ({app: why not}), ``versions``, ``casa_data`` (None without
    interactive clean); None when it said nothing."""
    for line in (out or "").splitlines():
        if line.startswith(LINE):
            try:
                rep = json.loads(line[len(LINE):])
            except ValueError:
                return None
            return rep if isinstance(rep, dict) else None
    return None


def describe(caps: Optional[dict]) -> str:
    """``visplot, interactive clean`` -- what a kernel (or an environment)
    can run, in words; ``"not known"`` when it was never checked."""
    if not caps:
        return "not known"
    can = [WHAT[a] for a in APPS if caps.get(a)]
    return ", ".join(can) if can else "neither visplot nor interactive clean"


def describe_data(data: Optional[dict], home: Optional[str] = None) -> str:
    """CASA's data as a kernel sees it, in a few words (paths in *home*
    with ``~``)."""
    if not data:
        return "not known"
    where = data.get("measurespath") or "?"
    if home and (where == home or where.startswith(home.rstrip("/") + "/")):
        where = "~" + where[len(home.rstrip("/")):]
    if data.get("ready"):
        vers = describe_versions(data.get("versions"))
        return (f"in {where}" + (f" ({vers})" if vers else "")
                + (" (auto-updated)" if data.get("auto_update") else ""))
    return data.get("why") or "not found"


def kernel_record(kernel_name: str) -> Optional[dict]:
    """Setup's record of the kernel a Jupyter kernel name (``cubevis-NAME``,
    ``cubevis-NAME-NODE`` on another node of a cluster, or NAME) stands for,
    or None (no setup state, or not one of its own)."""
    try:
        from . import state
        from .sessions import setup_kernel_name
        st = state.load()
        kernels = st.section("kernels")
    except Exception:
        return None
    for name in (setup_kernel_name(kernel_name, st), kernel_name):
        if name in kernels:
            return kernels[name]
    return None


class MissingCapability(RuntimeError):
    """The kernel cannot run the application (setup's record says so)."""


def recorded(kernel_name: str, app: str) -> Optional[bool]:
    """What setup recorded about *kernel_name* running *app*: True, False,
    or None (not one of its kernels, or never checked)."""
    caps = (kernel_record(kernel_name) or {}).get("capabilities")
    v = (caps or {}).get(app)
    return None if v is None else bool(v)


def missing_message(kernel_name: str, app: str, why: Optional[str] = None) -> str:
    """What ``MissingCapability`` says: why, and what to do."""
    if why is None:
        k = kernel_record(kernel_name) or {}
        why = ((k.get("capability_errors") or {}).get(app)
               or f"{NEEDS[app]} is not in its environment")
    return (f"kernel {kernel_name!r} cannot run {WHAT[app]}: {why}. "
            f"python -m cubevis.setup HOST (the host it is on) offers to add it to an environment "
            f"setup made; in your own environment, pip install \"cubevis[{app}]\" there")


def mark(kernel_name: str, app: str, can: bool, why: Optional[str] = None) -> None:
    """Record what a connection found: the kernel *can* run *app* or not
    (``why``).  The record follows the environment when it changed after
    setup checked it (a package installed, say).  Never raises."""
    try:
        from . import state
        from .sessions import setup_kernel_name
        st = state.load()
        kernels = st.section("kernels")
        name = setup_kernel_name(kernel_name, st)
        if name not in kernels:
            return
        k = kernels[name]
        caps = dict(k.get("capabilities") or {})
        if caps.get(app) == can:
            return
        caps[app] = can
        k["capabilities"] = caps
        errors = dict(k.get("capability_errors") or {})
        if can:
            errors.pop(app, None)
        elif why:
            errors[app] = why
        k["capability_errors"] = errors
        state.save(st)
    except Exception:
        pass


def require(kernel_name: str, app: str) -> None:
    """Refuse *kernel_name* for *app* when setup recorded that it cannot run
    it (``MissingCapability``, with what to do).  Silent when setup knows
    nothing about the kernel or its capabilities.

    Connections do not use it (2026-11-09): a record can be older than the
    environment (a package installed since), so they try, and say this when
    the worker cannot import what the application needs
    (``RemoteObjectConnection``)."""
    if recorded(kernel_name, app) is False:
        raise MissingCapability(missing_message(kernel_name, app) + ".")
