"""``setup HOST --devel``: kernels on HOST run this checkout's code, before it
is committed or released (Darrell, 2026-12-08).

The kernel-side code must be identical on both sides
(``cubevis._fingerprint``), so a development checkout whose kernel-side code
is no release's has no environment on a node until its code is there.
``--devel`` puts it there the way a release gets there, as a wheel:

1. ``build`` makes a wheel of the checkout cubevis is imported from
   (``checkout.checkout_root``) -- ``pdm build --no-sdist`` when pdm is
   installed, else ``pip wheel --no-deps`` (the same pdm-backend and
   ``pdm_build.py`` hook either way) -- into a temporary directory;
2. ``info`` reads its version and the kernel-side fingerprint the build hook
   stamped into its metadata, and setup refuses a wheel whose fingerprint
   is not this computer's (a build of other files than the ones imported);
3. ``put`` sends it to the node over setup's ssh (one file, a few MB, checked
   by its sha256) into ``<config>/wheels/<environment>/``;
4. ``hostsetup`` installs it in the environment of setup's own that is named
   for the kernel (``envmake.kernel_names``): made from it when there is
   none, updated in place (``envmake.update_pip``) when there is.

This is not the ``--sync-checkout`` / ``--wheel`` of 2026-10-31, removed on
2026-11-02 (notes section 50): nothing is copied as a tree or installed
editable there, and the environment it goes into is the kernel's own, so
pip's own install is the whole of the change on the node.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

from . import checkout, envmake, releases

BUILD_TIMEOUT = 600
PUT_TIMEOUT = 300


class DevelError(Exception):
    pass


def build_command(root: Path, out: Path) -> list:
    """How the wheel is built: pdm when it is on the PATH, else pip."""
    pdm = shutil.which("pdm")
    if pdm:
        return [pdm, "build", "--no-sdist", "-d", str(out)]
    return [sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(out), str(root)]


def build(root: Path, ui=None) -> Path:
    """A wheel of the checkout at *root*, in a new temporary directory
    (removed with the process's other temporary files by the caller:
    ``cleanup``).  DevelError when the build fails."""
    out = Path(tempfile.mkdtemp(prefix="cubevis-devel-"))
    cmd = build_command(root, out)
    if ui is not None:
        ui.log("devel build: " + " ".join(cmd))
    try:
        r = subprocess.run(cmd, cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, universal_newlines=True,
                           timeout=BUILD_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DevelError(f"cannot build a wheel of {root}: {exc}")
    if ui is not None:
        ui.log(r.stdout or "")
    wheels = sorted(out.glob("cubevis-*.whl"))
    if r.returncode or not wheels:
        tail = [l for l in (r.stdout or "").splitlines() if l.strip()][-3:]
        raise DevelError(f"building a wheel of {root} failed ({' '.join(cmd[:2])}): "
                         + (" / ".join(tail) or f"exit {r.returncode}"))
    return wheels[-1]


def info(wheel: Path) -> dict:
    """``{"version", "fingerprint"}`` of *wheel*, from its metadata (the
    fingerprint the build hook stamped; None when there is none)."""
    with zipfile.ZipFile(wheel) as z:
        meta = next((n for n in z.namelist() if re.match(r"[^/]+\.dist-info/METADATA$", n)), None)
        if meta is None:
            raise DevelError(f"{wheel.name} has no metadata")
        text = z.read(meta).decode("utf-8", "replace")
    head, _, body = text.partition("\n\n")
    m = re.search(r"^Version: *(\S+)", head, re.M)
    return {"version": m.group(1) if m else None,
            "fingerprint": releases.published_fingerprint(body or text)}


def cleanup(wheel: Optional[Path]) -> None:
    if wheel is not None:
        shutil.rmtree(wheel.parent, ignore_errors=True)


def local_wheel(c, here: str) -> dict:
    """This run's wheel of the checkout (built once per run):
    ``{"path", "version", "fingerprint"}``.  DevelError when there is no
    checkout, the build fails, or the wheel's kernel-side code is not
    *here* (this computer's fingerprint)."""
    got = getattr(c, "_devel_wheel", None)
    if got is not None:
        return got
    root = checkout.checkout_root()
    if root is None:
        raise DevelError("--devel needs cubevis imported from a checkout (a git clone with "
                         "its pyproject.toml); this one is installed from a package")
    ui = c.ui
    ui.say(f"Building a wheel of this checkout ({root}) ...")
    wheel = build(root, ui)
    meta = info(wheel)
    if meta["fingerprint"] != here:
        cleanup(wheel)
        raise DevelError(f"the wheel built from {root} has kernel-side code "
                         f"{meta['fingerprint'] or '(none stamped)'}, but cubevis here has {here}: "
                         "is cubevis imported from another directory than that checkout?")
    got = c._devel_wheel = {"path": wheel, **meta}
    ui.ok(f"built {wheel.name} (cubevis {meta['version']}, {here})")
    return got


def put(c, alias: str, python3: Optional[str], config_dir: str, env_name: str,
        wheel: Path) -> str:
    """Send *wheel* to the node *alias*, for environment *env_name*; its
    path there.  DevelError when it does not arrive."""
    data = wheel.read_bytes()
    req = envmake.request("put", config_dir, dir=env_name, file=wheel.name,
                          sha256=hashlib.sha256(data).hexdigest(),
                          data=base64.b64encode(data).decode("ascii"))
    try:
        res = envmake.call(c, alias, python3, req, timeout=PUT_TIMEOUT)
    except Exception as exc:                         # RemoteError, a timeout
        raise DevelError(f"cannot copy {wheel.name} there: {exc}")
    if not res.get("ok"):
        raise DevelError(f"cannot copy {wheel.name} there: {res.get('error')}")
    return res["path"]


def size_text(wheel: Path) -> str:
    return envmake.human_bytes(os.path.getsize(wheel))
