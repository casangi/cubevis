"""flag_report.py -- the "Describe pending flags" page of calplot (slice C2c).

``report_html(controller)`` is a standalone HTML page, as visplot's
(``visplot.flag_controls.report_html``): what is pending and what a new
flag would reach, then each operation in order -- flag or unflag, its
reason and reach, where it was made, and the solutions it names, per
antenna, window and receptor, with times in UTC -- and last, Python that
repeats the operations exactly on the table (``repeat_script``).

The script uses the same operations, not a selection: each names its
solutions, so ``CalTableReader.apply_flag_deltas`` gives the flags this
session has.  It ends by writing them (``commit_flags``: backup, read
back), commented out.
"""
from __future__ import annotations

import datetime
import html
import os
import time
from typing import Iterable

from .flags import ANY, reach_words

__all__ = ["report_html", "repeat_script", "solution_rows"]

#: at most this many times listed for one antenna, window and receptor
MAX_TIMES = 40

_CSS = """
  body { background:#1e1e2e; color:#cdd6f4; font-family: -apple-system,
         Helvetica, Arial, sans-serif; margin: 16px 24px; }
  h2 { color:#cdd6f4; border-bottom: 1px solid #45475a; padding-bottom: 6px; }
  h3 { color:#89b4fa; margin-top: 22px; margin-bottom: 6px; }
  p  { line-height: 1.5; }
  table.cv-tbl { border-collapse: collapse; margin: 4px 0 12px 0; }
  table.cv-tbl td, table.cv-tbl th { padding: 3px 12px 3px 0; vertical-align: top;
                                      font-size: 13px; text-align: left; }
  table.cv-tbl th { color:#a6adc8; font-weight: normal; border-bottom: 1px solid #45475a; }
  td.cv-k { color:#a6adc8; white-space: nowrap; }
  td.cv-v { color:#cdd6f4; }
  .cv-muted { color:#a6adc8; font-size: 13px; }
  pre.cv-py { background:#11111b; color:#cdd6f4; padding: 10px 12px; border-radius: 6px;
              font-size: 12px; overflow-x: auto; white-space: pre; }
"""


def _page(title: str, body: str) -> str:
    esc = html.escape
    return (f"<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\"><title>{esc(title)}</title>"
            f"<style>{_CSS}</style></head>\n<body><h2>{esc(title)}</h2>{body}</body></html>")


def _utc(t: float) -> str:
    return datetime.datetime.fromtimestamp(float(t), datetime.timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S.%f")[:-3]


def _all(v) -> str:
    return "all" if v == ANY else str(v)


def solution_rows(points: Iterable[tuple]) -> list[dict]:
    """The points of an operation per antenna, window and receptor:
    ``[{"antenna", "spw", "receptor", "channels", "times"}]`` ("all" for a
    widened column), in the order first named."""
    groups: dict = {}
    for t, a, w, r, c in points:
        g = groups.setdefault((a, w, r), {"channels": [], "times": []})
        if c not in g["channels"]:
            g["channels"].append(c)
        if t not in g["times"]:
            g["times"].append(t)
    out = []
    for (a, w, r), g in groups.items():
        chans = g["channels"]
        times = g["times"]
        out.append({"antenna": _all(a), "spw": _all(w), "receptor": _all(r),
                    "channels": "all" if ANY in chans else _ranges(sorted(chans)),
                    "times": ["all"] if ANY in times else [_utc(t) for t in sorted(times)]})
    return out


def _ranges(nums: list) -> str:
    """0,1,2,5 -> "0–2, 5"."""
    out, start, prev = [], None, None
    for n in nums:
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(f"{start}" if start == prev else f"{start}\u2013{prev}")
            start = prev = n
    if start is not None:
        out.append(f"{start}" if start == prev else f"{start}\u2013{prev}")
    return ", ".join(out)


def repeat_script(source: str, deltas) -> str:
    """Python that makes the same pending flags on *source*: the
    operations, applied in order, then (commented out) written."""
    lines = [
        f"# The pending flags of calplot on {os.path.basename(os.path.normpath(source))}, "
        f"{time.strftime('%Y-%m-%d %H:%M')}:",
        "# the same operations, applied in order to the table's flags.",
        "from cubevis.toolbox.calplot.flags import CalFlagDelta",
        "from cubevis.toolbox.calplot.reader import CalTableReader",
        "",
        f"table = CalTableReader.open({source!r})",
        "operations = [",
    ]
    for d in deltas:
        pts = ",\n        ".join(repr(tuple(p)) for p in d.points)
        args = [f"flag={d.flag!r}", f"points=[\n        {pts}]"]
        if d.reach:
            args.append(f"reach={tuple(d.reach)!r}")
        if d.reason:
            args.append(f"reason={d.reason!r}")
        lines.append(f"    CalFlagDelta({', '.join(args)}),")
    lines += [
        "]",
        "print(table.apply_flag_deltas(operations))   # {'flagged': ..., 'unflagged': ...}",
        "# table.commit_flags()                         # write them (backed up, read back)",
    ]
    return "\n".join(lines) + "\n"


def _sharing_rows(sh: dict, row, esc) -> list:
    """The table flagged elsewhere (``CalTableReader.flag_sharing``)."""
    out = []
    if sh.get("others"):
        from .sharing import describe
        out.append(row("Pending elsewhere", esc("; ".join(describe(m) for m in sh["others"]))
                       + " <span class='cv-muted'>(other windows with pending flags on this "
                         "table: flags written from either are kept; where both change one "
                         "solution, the last Write wins)</span>"))
    if sh.get("solutions"):
        when = time.strftime("%H:%M", time.localtime(float(sh.get("at") or 0)))
        text = (f"{int(sh['solutions']):,} solution flag(s), last at {esc(when)}; the counts "
                "above are against the table as it is now")
        if sh.get("conflicts"):
            text += (f". <b>{int(sh['conflicts']):,}</b> of them are changed back by the "
                     "pending operations here (writing them changes those back)")
        out.append(row("Written elsewhere since opened", text))
        listed = sh.get("conflict_list") or []
        if listed:
            items = ", ".join(
                f"{esc(c['antenna'])} spw {c['spw']}"
                + (f" {esc(c['receptor'])}" if c.get("receptor") else "")
                + f" {esc(_utc(c['time']))} \u2192 {'flagged' if c['flag_here'] else 'unflagged'}"
                for c in listed)
            more = int(sh["conflicts"]) - len(listed)
            out.append(row("Changed back here", items + (f" \u2026 and {more:,} more"
                                                         if more > 0 else "")))
    return out


def report_html(ctl) -> str:
    """The page for the ``CalFlagController`` *ctl*."""
    esc = html.escape
    p = ctl._plotter
    info = p.info
    source = str(getattr(p, "_path", "") or info.source or "")
    deltas = ctl.db.deltas()
    counts = ctl.counts()
    sharing = ctl.sharing() if hasattr(ctl, "sharing") else {}

    def row(k, v):
        return f"<tr><td class='cv-k'>{esc(k)}</td><td class='cv-v'>{v}</td></tr>"

    n_flag = sum(1 for d in deltas if d.flag)
    summary = "".join([
        row("Table", esc(source) + f" <span class='cv-muted'>({esc(info.caltype)})</span>"),
        row("Pending operations", f"{len(deltas)} ({n_flag} flag, {len(deltas) - n_flag} unflag)"),
        row("Solutions changed", f"{counts['flagged']:,} flagged, {counts['unflagged']:,} "
                                 "unflagged (from the table's flags, all operations applied)"),
        *_sharing_rows(sharing, row, esc),
        row("Undo / redo available", f"{'yes' if ctl.db.can_undo() else 'no'} / "
                                     f"{'yes' if ctl.db.can_redo() else 'no'}"),
        row("Flag reaches (now set)", esc("; ".join(reach_words(ctl.reach)) or "as drawn")),
        row("Reason (now set)", esc(ctl.reason) or "\u2014"),
        row("Show flagged solutions", "on" if p.source.show_flagged else "off"),
        row("Written to the table", "no \u2014 pending flags live only in this session until "
                                    "written (Export / commit \u2192 Write flags) or saved as "
                                    "JSON"),
    ])
    parts = [f"<table class='cv-tbl'>{summary}</table>"]
    if not deltas:
        parts.append("<p>No pending flag operations.</p>")
    for d in deltas:
        prov = d.info
        rows = [row("Action", esc(d.verb)),
                *([row("Reason", esc(d.reason))] if d.reason else []),
                row("Reach", esc("; ".join(reach_words(d.reach)) or "as drawn")),
                row("Solutions (when made)", f"{d.n_solutions:,}" if d.n_solutions is not None
                    else "\u2014")]
        made = [str(prov.get("tool", "")) or "script"]
        if prov.get("label") or prov.get("quantity"):
            made.append(f"on {prov.get('label') or prov.get('quantity')}")
        if prov.get("view"):
            made.append(f"({prov['view']})")
        rows.append(row("Made with", esc(" ".join(made))))
        extra = []
        if prov.get("relative_to"):
            extra.append(f"phase relative to {prov['relative_to']}")
        if prov.get("receptor_pair"):
            extra.append("receptor ratio or difference")
        if prov.get("phase"):
            extra.append(f"phase {prov['phase']}")
        if extra:
            rows.append(row("As drawn", esc(", ".join(extra))))
        rows.append(row("Created", esc(time.strftime("%Y-%m-%d %H:%M:%S",
                                                      time.localtime(d.created)))))
        sol = solution_rows(d.points)
        trs = []
        for g in sol:
            times = g["times"]
            shown = ", ".join(times[:MAX_TIMES]) + (f" \u2026 ({len(times)} times)"
                                                    if len(times) > MAX_TIMES else "")
            trs.append(f"<tr><td>{esc(g['antenna'])}</td><td>{esc(g['spw'])}</td>"
                       f"<td>{esc(g['receptor'])}</td><td>{esc(g['channels'])}</td>"
                       f"<td>{esc(shown)}</td></tr>")
        parts.append(
            f"<h3>#{d.seq} \u2014 {esc(d.describe())}</h3>"
            f"<table class='cv-tbl'>{''.join(rows)}</table>"
            "<table class='cv-tbl'><tr><th>Antenna</th><th>Window</th><th>Receptor</th>"
            f"<th>Channels</th><th>Times (UTC)</th></tr>{''.join(trs)}</table>")
    if deltas:
        parts.append("<h3>Repeat these flags in Python</h3>"
                     "<p class='cv-muted'>The same operations, applied in order to the table's "
                     "flags: the flags this session has. The last line writes them.</p>"
                     f"<pre class='cv-py'>{esc(repeat_script(source, deltas))}</pre>")
    name = os.path.basename(os.path.normpath(source)) or "calplot"
    return _page(f"Pending flags \u2014 {name}", "".join(parts))
