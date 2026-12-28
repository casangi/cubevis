"""help_text.py -- calplot's help in the status area (2026-12-18).

What the status area shows while the pointer is over each of calplot's
controls, as hint specs (``cubevis.toolbox.window.help_text``): a short
text, and the label of its long form in the documentation,
``docs/source/applications/calplot_help.md`` (``cp-`` labels, which the
documentation build turns into ``help/<label>.html``).  **?** opens the
entry of the help showing; a help with an entry shows a **ⓘ**.

The machinery is shared with visplot (``toolbox/window``, M0d); what is
calplot's is the texts here and the documentation page.
``tests/manual/calplot/test_calplot_help.py`` checks every label is
defined in the documentation and every text without one fits the area.
"""
from __future__ import annotations

from cubevis.toolbox.window.help_text import INDEX_LABELS, marker

#: the entry the toolbar's Help button opens (the top of calplot's page)
INDEX = INDEX_LABELS["calplot"]

#: name -> (what the status area shows, the documentation entry)
HELP = {
    # the toolbar
    "chips": ("<b>Quantity, SPW, Ant</b> \u2014 what is plotted. \u25c0 \u25b6 step the "
              "quantity (the views of this table type), one spectral window, one antenna "
              "(from all: the first). Keys: \u2191 \u2193, [ ], \u2190 \u2192.",
              "cp-stepping"),
    "pages": ("<b>Pages</b> \u2014 when there are more antennas than cells: first, "
              "previous, next, last page (PgUp, PgDn).",
              "cp-grid"),
    "help": ("<b>Help</b> \u2014 open calplot's documentation in a separate tab. Whatever "
             "this area shows that has more to read carries a <b>\u24d8</b>: press <b>?</b> "
             "to open it.",
             INDEX),
    "back": ("<b>\u25c0 Grid</b> \u2014 back to the grid, and the antennas it showed "
             "(Esc or G).",
             "cp-cell"),
    # the Data drawer
    "open": ("<b>Open\u2026</b> \u2014 another calibration table in a new tab, or a measurement "
             "set in visplot; this tab stays open. The list is where the table is read "
             "(the kernel's computer, if remote).",
             "cp-open"),
    "table": ("<b>Table</b> \u2014 the calibration table: its type, antennas, windows, "
              "receptors, reference antenna, time range, and how many solutions are "
              "flagged.",
              "cp-table"),
    "antennas": ("<b>Antennas</b> \u2014 tick those to show, one cell each (none or all "
                 "ticked: all). \u25c0 \u25b6 show one at a time.",
                 "cp-selection"),
    "spws": ("<b>Spectral windows</b> \u2014 tick those to show (none or all ticked: all); "
             "their solutions share a cell, in color by receptor. \u25c0 \u25b6 one at a "
             "time.",
             "cp-selection"),
    "all": ("<b>All antennas and windows</b> \u2014 back to everything, and out of an "
            "opened cell (key A).",
            "cp-selection"),
    # the View drawer
    "quantity": ("<b>Quantity</b> \u2014 the views of this table type, the first being "
                 "what it opens with. A view is a grid (a cell per antenna) or one plot "
                 "(K's delay by antenna, all antennas overlaid).",
                 "cp-views"),
    "flagged": ("<b>Show flagged solutions</b> \u2014 draw them as crosses, gray when written, "
                "magenta when not yet written, so they can be unflagged; hidden, a line breaks "
                "where one was.",
                "cp-flagged"),
    # the Flag drawer and the flag strip (C2b)
    "flag_how": ("<b>Flagging</b> \u2014 in one plot (a cell opened, or one antenna): "
                 "<b>Flag</b> or "
                 "<b>Unflag</b> in its toolbar, then drag a box or click a solution. Nothing "
                 "is written until Write flags.",
                 "cp-flagging"),
    "flag_reach": ("<b>Flag reaches</b> \u2014 what a flag takes besides the solutions drawn: "
                   "the other receptor, every window, every antenna at those times, every "
                   "channel. Stays as set.",
                   "cp-flag-reach"),
    "flag_reason": ("<b>Reason</b> \u2014 stored with each flag made from now on: in the "
                    "saved file and the description of pending flags.",
                    "cp-flag-reason"),
    "flag_undo": ("<b>Undo, Redo, Clear</b> \u2014 the pending flags, one operation at a "
                  "time (U, Shift+U); Clear drops them all, and Undo brings them back.",
                  "cp-flag-undo"),
    "flag_pin": ("<b>\U0001f4cc</b> \u2014 keep the flag bar shown (B); otherwise it shows "
                 "while Flag or Unflag is chosen or the Flag drawer is open.",
                 "cp-flag-undo"),
    "flag_report": ("<b>Describe pending flags</b> \u2014 a page in a new tab: each pending "
                    "operation, its reason, reach and solutions (times in UTC), and Python "
                    "that repeats them on the table.",
                    "cp-flag-report"),
    "flag_export": ("<b>Export / commit</b> \u2014 save the pending flags as a file, load "
                    "one, write them to the table (backed up, read back), or restore a "
                    "backup. Nothing happens until <b>Go</b>.",
                    "cp-flag-export"),
    "time_axis": ("<b>Time axis</b> \u2014 clock time, or the solutions in order: each "
                  "solution time's place in the table, without the empty time between "
                  "scans, the scan changes marked.",
                  "cp-time-axis"),
    "badge": ("<b>Badge</b> \u2014 a statistic in each cell's corner: noise (solution to "
              "solution), spread (about each line's mean), % flagged, median SNR. A cell "
              "far beyond the others, on the worse side, is outlined.",
              "cp-badges"),
    "worst": ("<b>Worst first</b> \u2014 order the cells by the badge's statistic, the "
              "worst on page 1.",
              "cp-badges"),
    "phase": ("<b>Phase</b> \u2014 wrapped in \u00b1180\u00b0, or unwrapped along time "
              "(frequency for a bandpass), line by line.",
              "cp-phase"),
    "refant": ("<b>Relative to</b> \u2014 phase, delay and rate less another antenna's, "
               "as if the table were solved with it as the reference.",
               "cp-refant"),
    "pair": ("<b>Receptors</b> \u2014 each one, or the two as one: amplitude (and Tsys, "
             "SNR) as their ratio, phase (and delay, rate) as their difference.",
             "cp-receptors"),
    "grid": ("<b>Rows, Cols, Scale</b> \u2014 the grid's shape, and whether the cells "
             "share their axes (common) or each has its own (per cell).",
             "cp-grid"),
    "save": ("<b>Save PNG\u2026</b> \u2014 this page, or every page, as PNG files where Python "
             "runs, named by a pattern: {table}, {view}, {page}; {antenna} for a file per "
             "antenna, {spw} per window. A folder in it is made.",
             "cp-save"),
    "defaults": ("<b>Save my defaults\u2026</b> \u2014 the theme, the PNG name pattern and the Flag "
                 "reaches, for "
                 "the next calplot. Only what differs from the defaults is written; an argument "
                 "to calplot still wins.",
                 "cp-defaults"),
    "theme": ("<b>Light / Dark</b> \u2014 the window's colors and the cells' palettes.",
              None),
}

#: the status line's entry: what each of its parts says
STATUS_LABEL = "cp-status"


def status_marker() -> str:
    """The status line's mark (its \u24d8 opens ``cp-status``)."""
    return marker(STATUS_LABEL)
