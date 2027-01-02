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
Since C1e4 the same day both applications' Open rows list both kinds
(:data:`OPENABLE`) and open each in its own application
(:data:`APP_FOR_KIND`), in the same group of tabs and, remotely, on the
same kernel; the row's page side (:data:`OPEN_JS`, :data:`BROWSER_JS`,
:data:`PICK_JS`) and :func:`show_in_new_tab` are here.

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
    # calibration on the fly (A1a): a calibration is for its own MS
    "callib", "gaintable", "gainfield", "interp", "spwmap", "calwt",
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
    table whose ``table.info`` says ``Type = Calibration``.  A saved
    visplot view (a plain file ending ``.view.json``, V 2027-01-01) is of
    kind ``"view"``, listed when *want* asks for it.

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
            return "view" if q.endswith(".view.json") else "file"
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
        if not os.path.isdir(q) and not ("view" in want and name.endswith(".view.json")):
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


async def show_in_new_tab(group: "WindowGroup", other, path: str,
                          what: str = "a new tab") -> dict:
    """Show *other* (a plotter built off the loop: visplot's or calplot's)
    in a browser tab of its own and serve it as one of *group*'s tabs.
    Returns the page's reply (``{status, message}``)."""
    from uuid import uuid4
    from cubevis import exe
    loop = asyncio.get_running_loop()
    try:
        app_context, _task = other(exe.Context(exe.Mode.SYNC), uuid4())
        # writes the page and opens the browser on it (webbrowser): off
        # the loop too, a browser start can take a moment
        await loop.run_in_executor(None, app_context.show)
    except Exception as exc:                                # noqa: BLE001 -- said on the page
        log.warning("showing %r failed", path, exc_info=True)
        try:
            other.close()
        except Exception:                                   # noqa: BLE001
            pass
        return {"status": "error", "message": f"Could not show {path}: {exc}"}
    group.start(other)
    return {"status": "ok", "message": f"Opened {os.path.basename(path)} in {what}"}


class WindowGroup:
    """The plotters one ``visplot(...)`` (or ``calplot(...)``) call has
    shown, each in its own tab, on one event loop -- since calplot C1e4,
    either application's: a calibration table opened from visplot is a
    calplot in the same group, and a measurement set from calplot a visplot.
    A plotter in it has ``_task_server()``, ``_source_path``, ``_closed``
    and ``close()``.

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

    def notify(self, sender, event: str, **details) -> int:
        """Tell the group's other tabs that *event* happened in *sender*
        (A2, 2026-12-29: calplot's ``"caltable_written"``, with ``path`` and
        ``remote``).  Each open plotter with a ``_group_event(event,
        **details)`` method decides what it means for it.  Returns how many
        were told.  Never raises: a tab that fails is logged."""
        told = 0
        for p in list(self.plotters):
            if p is sender or getattr(p, "_closed", False):
                continue
            handler = getattr(p, "_group_event", None)
            if handler is None:
                continue
            try:
                handler(event, **details)
                told += 1
            except Exception:                               # noqa: BLE001
                log.exception("telling the tab for %s about %s failed",
                              getattr(p, "_source_path", "?"), event)
        return told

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


# ---------------------------------------------------------------------- #
# The Open row's page side (moved from visibility_plotter, calplot C1e4)   #
# ---------------------------------------------------------------------- #

#: what the Open rows list and open: measurement sets (visplot) and
#: calibration tables (calplot), each opened in its own application
OPENABLE = ("msv2", "msv4", "caltable")
#: the application that opens a kind of data
APP_FOR_KIND = {"msv2": "visplot", "msv4": "visplot", "caltable": "calplot"}

#: CustomJS of the Open button (and Enter in the path field): send the path;
#: a folder lists instead.  Args: ctrl, ids (open_ms), notify_div, row,
#: path_input, go_btn.
OPEN_JS = """
const path = (path_input.value || '').trim();
if (!path) {
    if (notify_div) notify_div.text = '\u26a0 Give the path of a measurement set or a calibration table';
    return;
}
go_btn.disabled = true;
if (notify_div) notify_div.text = 'Opening ' + path + ' in a new tab\u2026';
if (window.__cvSetBusy) window.__cvSetBusy(true);
ctrl.send(ids['open_ms'], {path: path}, function (resp) {
    go_btn.disabled = false;
    if (window.__cvSetBusy) window.__cvSetBusy(false);
    window.__cvOpenReply = resp || null;          // the last reply, for a check to read
    const ok = !!(resp && resp.status === 'ok');
    if (ok) { row.visible = false; path_input.value = ''; }
    // a folder: list it instead (the browser)
    if (resp && resp.status === 'browse' && window.__cvOpenMsShow) {
        window.__cvOpenMsShow(resp.listing);
        if (notify_div) notify_div.text = '';
        return;
    }
    if (!notify_div) return;
    if (!resp) { notify_div.text = '\u26a0 Not opened: no reply'; return; }
    notify_div.text = (ok ? '\u2713 ' : '\u26a0 ') + (resp.message || '');
});
"""

# The Open browser (Darrell, 2026-12-09): window.__cvOpenMsList(path) asks
# Python for a folder's listing (null: where this plotter's data are) and
# window.__cvOpenMsShow(listing) puts it in the list.  An option's value is
# "<kind>|<path>": a folder (or "up") lists that folder, data (an MS, a
# calibration table, C1e4) fill the path.  An init script; args: ctrl, ids
# (open_ms_list), list, dir_div, path_input, go, go_btn.
BROWSER_JS = """
const esc = (t) => String(t).replace(/&/g, '&amp;').replace(/</g, '&lt;');
window.__cvOpenMsShow = function (ls) {
    if (!ls) return;
    window.__cvOpenMsDir = ls.path;
    let head = '<b>' + esc(ls.path) + '</b>';
    if (ls.error) head += '<br>\u26a0 ' + esc(ls.error);
    else if (!ls.entries.length) head += '<br>(no measurement sets, calibration tables or folders)';
    if (ls.truncated) head += '<br>(the first ' + ls.entries.length + ' only)';
    dir_div.text = head;
    const opts = [];
    if (ls.parent) opts.push(['dir|' + ls.parent, '\u2191 ..']);
    for (const e of ls.entries) {
        const name = e[0], kind = e[1], path = e[2];
        if (kind === 'msv2' || kind === 'msv4')
            opts.push([kind + '|' + path, '\u25c6 ' + name + '  (' + (kind === 'msv2' ? 'MSv2' : 'MSv4') + ')']);
        else if (kind === 'caltable')
            opts.push([kind + '|' + path, '\u25c7 ' + name + '  (cal table)']);
        else opts.push(['dir|' + path, '\U0001F4C1 ' + name + '/']);
    }
    list.value = [];
    list.options = opts;
    // a double click on an MS opens it (once the list's view exists)
    const index = (typeof Bokeh !== 'undefined') ? Bokeh.index : null;
    const lv = index && index.find_one ? index.find_one(list) : null;
    const el = lv ? (lv.input_el || null) : null;
    if (el && !el.__cvDbl) {
        el.__cvDbl = true;
        el.addEventListener('dblclick', function () {
            const v = (list.value || [])[0] || '';
            const m = /^(msv[24]|caltable)[|]/.exec(v);
            if (m) { path_input.value = v.slice(m[0].length); go.execute(go_btn); }
        });
    }
};
window.__cvOpenMsList = function (path) {
    dir_div.text = 'Listing\u2026';
    // a folder on a remote kernel's host can take a while (2026-12-20)
    if (window.__cvSetBusy) window.__cvSetBusy(true);
    ctrl.send(ids['open_ms_list'], {path: path}, function (resp) {
        if (window.__cvSetBusy) window.__cvSetBusy(false);
        if (!resp || resp.status !== 'ok') {
            dir_div.text = '\u26a0 ' + esc((resp && resp.message) || 'no reply');
            return;
        }
        window.__cvOpenMsShow(resp.listing);
    });
};
"""

#: the list's value: a folder lists it, data fill the path.  Args: path_input.
PICK_JS = """
const v = (cb_obj.value || [])[0];
if (!v) return;
const i = v.indexOf('|'), kind = v.slice(0, i), path = v.slice(i + 1);
if (kind === 'msv2' || kind === 'msv4' || kind === 'caltable') path_input.value = path;
else if (window.__cvOpenMsList) window.__cvOpenMsList(path);
"""
