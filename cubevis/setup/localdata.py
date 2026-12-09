"""CASA's data on the computer setup runs on (notes section 85).

``python -m cubevis.setup status`` shows which data this computer's CASA
uses and its version; ``update-data`` offers (it never does it without
asking, ``--local`` says yes) to bring it to the newest, as casaconfig
downloads it (``capabilities.DATA_PROGRAM``).  Only data casaconfig
maintains (its ``readme.txt``) in a directory this user owns is updated:
a site's shared copy, the casadata package, or a clone of casa-data are
someone else's to update, and setup says so.

Both run this computer's Python in a process of its own (importing
casaconfig reads ``~/.casa/config.py``, and the download prints as it
goes), from a scratch directory, so that nothing in the current directory
is imported.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Optional

from . import capabilities as C

LINE = "CUBEVIS-LOCALDATA "

PROBE = r'''
import json, os, sys
def main():
    try:
        from casaconfig import config as cfg, get_data_info
    except Exception as exc:
        return {"casaconfig": False, "why": "%s: %s" % (type(exc).__name__, exc)}
    mp = cfg.measurespath
    out = {"casaconfig": True, "measurespath": mp, "files": list(cfg.load_success()[1:]),
           "auto_update": bool(cfg.measures_auto_update or cfg.data_auto_update)}
    if not mp:
        out["why"] = "no measurespath is set"
        return out
    try:
        info = get_data_info(path=mp) or {}
    except Exception as exc:
        info = {}
        out["why"] = "%s: %s" % (type(exc).__name__, exc)
    out["versions"] = dict((t, {"version": (info.get(t) or {}).get("version"),
                                "date": (info.get(t) or {}).get("date")})
                           for t in ("casarundata", "measures") if info.get(t))
    if os.path.isdir(mp):
        st = os.stat(mp)
        rv = (info.get("casarundata") or {}).get("version")
        if st.st_uid != os.getuid():
            out["why"] = "it belongs to someone else (a site's copy: its owner updates it)"
        elif not os.access(mp, os.W_OK | os.X_OK):
            out["why"] = "it cannot be written"
        elif rv in ("unknown", "invalid") or (os.listdir(mp) and not rv):
            out["why"] = ("casaconfig does not maintain it (the casadata package, a clone of "
                          "casa-data, or other files): update it the way it was installed")
        else:
            out["updatable"] = True
    else:
        parent = os.path.dirname(mp.rstrip("/")) or "/"
        if os.path.isdir(parent) and os.access(parent, os.W_OK | os.X_OK):
            out["updatable"] = True
            out["missing"] = True
        else:
            out["why"] = "it does not exist, and %s cannot be written" % parent
    return out
print("\n" + "CUBEVIS-LOCALDATA " + json.dumps(main()))
'''


def _run(args, stream=False, timeout=None):
    with tempfile.TemporaryDirectory(prefix="cubevis-data-") as d:
        if not stream:
            r = subprocess.run([sys.executable] + args, cwd=d, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
            return r.returncode, r.stdout.decode("utf-8", "replace")
        p = subprocess.Popen([sys.executable] + args, cwd=d, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = []
        for raw in p.stdout:
            line = raw.decode("utf-8", "replace")
            out.append(line)
            if line.strip() and not line.startswith(C.DATA_LINE):
                sys.stdout.write("    " + line)
                sys.stdout.flush()
        return p.wait(), "".join(out)


def report() -> Optional[dict]:
    """This computer's CASA data: ``casaconfig`` (False: not installed
    here, ``why``), ``measurespath``, ``versions``, ``updatable`` (or
    ``why`` not), ``files`` (the configuration files read).  None when the
    probe said nothing."""
    try:
        _, out = _run(["-c", PROBE], timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in reversed(out.splitlines()):
        if line.startswith(LINE):
            try:
                return json.loads(line[len(LINE):])
            except ValueError:
                return None
    return None


def describe(rep: Optional[dict], home: Optional[str] = None) -> str:
    """One line for ``status``."""
    home = home or os.path.expanduser("~")
    if not rep:
        return "not known (its check said nothing)"
    if not rep.get("casaconfig"):
        return "none here (no casaconfig in this Python)"
    mp = rep.get("measurespath") or "?"
    if mp == home or mp.startswith(home.rstrip("/") + "/"):
        mp = "~" + mp[len(home.rstrip("/")):]
    vers = C.describe_versions(rep.get("versions"))
    return (f"{mp}" + (f": {vers}" if vers else ": no data yet" if rep.get("missing") else "")
            + ("; CASA updates it itself" if rep.get("auto_update") else "")
            + ("" if rep.get("updatable") else f" (not updated by setup: {rep.get('why')})"))


def update(path: str) -> tuple:
    """Bring this computer's data at *path* to the newest: (ok, versions
    or why)."""
    try:
        rc, out = _run(["-c", C.DATA_PROGRAM, path], stream=True)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    vers = C.data_versions(out)
    if rc or not vers:
        last = [l.strip() for l in out.splitlines() if l.strip()]
        return False, (last[-1] if last else f"exit {rc}")
    return True, vers
