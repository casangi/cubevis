"""open_ms.py
=============
"Open MS..." (issue #49): open another measurement set from a running
visplot, in a new plotter shown in a new browser tab.  Both tabs stay open.

Why a new plotter and not the same one with other data: everything the GUI
offers (tables, panels, the grid, the flags with their pending edits,
caches) is built from the data, and with no Bokeh server Python cannot
reshape a page that is already shown.  A browser tab is the one route every
front end has (a notebook cannot add an output later; in Colab not at all).

What is here
------------
* ``WindowGroup``: the plotters one ``visplot(...)`` call has shown.  The
  first one's task server (the one ``exe.Context.execute`` runs) waits, after
  its own Done, for the others, so ``visplot()`` returns once every tab is
  done and the event loop the others run on is not stopped under them.
  Done in one tab ends only that tab.
* ``sibling_arguments``: the constructor arguments for the new plotter: the
  first plotter's, without what belongs to its data (the path and the data
  selection, ``raster_corr`` and ``datacolumn``, which another MS may not
  have).  Preferences (``prefs=``) are the same, so "Save my defaults..."
  made in one tab is what a tab opened later starts with.
* ``list_dir``: a folder's measurement sets and sub-folders, for the browser
  in the Open MS row, and what a typed path is, before any plotter is built.
  Run where the data are read: here, or (sent as source) in the plotter's
  worker on the kernel's host.

Same process, one plotter per tab (the issue's suggested start).  Nothing
here assumes that: a plotter in its own process would replace
``WindowGroup.start`` and keep the rest.

Shared with calplot (M0d, 2026-12-18): ``list_dir`` lists what an
application opens (``want=``: measurement sets for visplot, calibration
tables for calplot, kind ``"caltable"``), and ``sibling_arguments`` drops
the application's own data arguments (``data_arguments=``, ``path_arg=``).

Remote sessions (``kernel_name=``): the new plotter uses the first one's
kernel, with a new worker of its own (``RemoteObjectConnection.sibling``),
so a second MS costs no new connection (about 2.5 minutes on zuul06).  The
kernel is shut down when the last plotter using it closes.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)

#: constructor arguments that describe the data or a selection in it, and so
#: are not carried to a plotter opened on other data
DATA_ARGUMENTS = frozenset((
    "vis", "ms", "ps",
    "field", "spw", "antenna", "scan", "timerange", "uvrange", "correlation",
    "time_range", "freq_range", "uvdist_range",
    # another MS may not have the product or the column
    "raster_corr", "datacolumn",
    # a headless export, never a GUI
    "plotfile", "headless",
))


def sibling_arguments(init_args: Dict[str, Any], path: str, *,
                      data_arguments=DATA_ARGUMENTS, path_arg: str = "vis") -> Dict[str, Any]:
    """The arguments for a plotter on *path* opened from one built with
    *init_args*: every argument but *data_arguments* (visplot's
    ``DATA_ARGUMENTS`` by default), and ``<path_arg>=path`` (visplot's
    ``vis=``, either format, detected where the data are; calplot's
    ``caltable=``)."""
    kw = {k: v for k, v in init_args.items() if k not in data_arguments}
    kw[path_arg] = path
    return kw


def normalize_path(path: str) -> str:
    """``~`` expanded and the trailing ``/`` dropped (what a pasted path
    often has); relative paths stay relative, to the Python's directory."""
    p = os.path.expanduser(str(path or "").strip())
    if len(p) > 1:
        p = p.rstrip("/") or "/"
    return p


def same_data(a: Optional[str], b: Optional[str]) -> bool:
    """Whether two paths name the same data on this machine (a remote path
    that does not exist here compares as text)."""
    if not a or not b:
        return False
    a, b = normalize_path(a), normalize_path(b)
    if os.path.exists(a) and os.path.exists(b):
        try:
            return os.path.samefile(a, b)
        except OSError:
            pass
    return os.path.abspath(a) == os.path.abspath(b)


def error_text(exc: BaseException, path: str) -> str:
    """What the page says when opening *path* failed: the error, without a
    remote traceback or the remote call's name, and without ``vis=``."""
    text = str(exc).split("\n--- remote traceback ---", 1)[0].strip()
    if text.startswith("remote call to ") and "failed: " in text:
        text = text.split("failed: ", 1)[1]
    text = text.replace(f"vis={path!r}", repr(path))
    return text or type(exc).__name__


def list_dir(path, limit=2000, want=("msv2", "msv4")):
    """The folder *path* on this machine, for the Open MS browser: what
    *path* is (``kind``: ``"msv2"``, ``"msv4"``, ``"caltable"``, ``"dir"``,
    ``"file"`` or ``"missing"``), its absolute form and parent, and -- for a
    folder -- the entries of a kind in *want* (first: measurement sets for
    visplot, ``("caltable",)`` for calplot) and the other folders, each
    ``[name, kind, path]``.  Hidden entries and plain files are left out;
    an MS or a table is not looked into.  A calibration table is a casacore
    table whose ``table.info`` says ``Type = Calibration``.

    Self-contained (its source is sent to a remote worker as it is, so it
    works on a kernel whose cubevis predates it): only ``os`` and
    ``data_format.detect_data_format``."""
    import os
    try:
        from cubevis.toolbox.visplot.data_format import detect_data_format
    except Exception:                                   # noqa: BLE001
        detect_data_format = None

    def caltable(q):
        try:
            with open(os.path.join(q, "table.info"), encoding="utf-8", errors="replace") as f:
                for line in f:
                    key, eq, value = line.partition("=")
                    if eq and key.strip().lower() == "type":
                        return value.strip().lower() == "calibration"
        except OSError:
            pass
        return False

    def kind(q):
        if not os.path.exists(q):
            return "missing"
        if not os.path.isdir(q):
            return "file"
        if os.path.isfile(os.path.join(q, "table.dat")) and caltable(q):
            return "caltable"
        if detect_data_format is not None:
            try:
                return detect_data_format(q)
            except Exception:                           # noqa: BLE001
                pass
        return "dir"

    p = os.path.abspath(os.path.expanduser(str(path or ".").strip() or "."))
    out = {"path": p, "kind": kind(p),
           "parent": os.path.dirname(p) if p != os.path.dirname(p) else None,
           "entries": [], "truncated": False}
    if out["kind"] != "dir":
        return out
    try:
        names = sorted(os.listdir(p), key=str.lower)
    except OSError as exc:
        out["error"] = f"cannot read {p}: {exc.strerror or exc}"
        return out
    data, dirs = [], []
    for name in names:
        if name.startswith("."):
            continue
        q = os.path.join(p, name)
        if not os.path.isdir(q):
            continue
        k = kind(q)
        if k in want:
            data.append([name, k, q])
        elif k == "dir":
            dirs.append([name, k, q])
        else:
            continue                    # data of another kind: not this application's
        if len(data) + len(dirs) >= limit:
            out["truncated"] = True
            break
    out["entries"] = data + dirs
    return out


def remote_list_code(path: str, want=("msv2", "msv4")) -> str:
    """Statements for a remote worker's ``exec_code`` that list *path* on
    the kernel's host (``list_dir``, sent as source) into ``_result``."""
    import inspect
    return (inspect.getsource(list_dir)
            + f"\n_result = list_dir({str(path)!r}, want={tuple(want)!r})\n")


class WindowGroup:
    """The plotters one ``visplot(...)`` call has shown, each in its own
    tab, on one event loop.

    ``root`` is the first plotter: its task server is what
    ``exe.Context.execute`` runs, so it is the one that must not return
    while another tab is open (``wait_for_others``)."""

    def __init__(self, root) -> None:
        self.root = root
        self.plotters: List[Any] = [root]
        self._tasks: List[asyncio.Future] = []

    def open_paths(self) -> List[str]:
        """The data of every plotter still open."""
        return [p._source_path for p in self.plotters
                if not getattr(p, "_closed", False)
                and getattr(p, "_source_path", None)]

    def start(self, plotter) -> asyncio.Future:
        """Run *plotter*'s task server on the running loop, as one of this
        group's tabs."""
        plotter._window_group = self
        self.plotters.append(plotter)
        task = asyncio.ensure_future(plotter._task_server())

        def _ended(t, plotter=plotter):
            if not t.cancelled() and t.exception() is not None:
                log.error("the tab for %s ended with an error: %s",
                          plotter._source_path, t.exception())
            try:
                self.plotters.remove(plotter)
            except ValueError:
                pass
        task.add_done_callback(_ended)
        self._tasks.append(task)
        return task

    async def wait_for_others(self) -> None:
        """Wait until every tab opened from this group is done (one opened
        while waiting included)."""
        while True:
            pending = [t for t in self._tasks if not t.done()]
            if not pending:
                return
            log.info("%d other tab(s) still open; waiting for them",
                     len(pending))
            await asyncio.wait(pending)
