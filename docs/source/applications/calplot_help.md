(cp-help)=

# calplot controls, in full

This page is the long form of the descriptions in the `calplot` window's
status area: what a **ⓘ** there leads to. Pressing **?** in the window
opens this page at the entry for what the status area is showing; the
toolbar's **? Help** opens it here, at the top. Starting `calplot` and
its arguments are in [](calplot_starting.md).

*Updated 2026-12-18 (first version of calplot).*

(cp-status)=

## The status line

The line at the bottom of the window says what is shown, in this order:

* the table's file name and its type (G, B, K, Fringe, Tsys, ...);
* the view (for example *Delay against time*): see {ref}`cp-views`;
* the antennas shown (all of them, a few by name, or *n of m*) and the
  spectral windows (*spw all of 4*, or the ids);
* *flagged shown*, when flagged solutions are drawn: see {ref}`cp-flagged`;
* the phase and receptor options in use (*relative to BR*, *R/L*,
  *unwrapped*), with a note in parentheses when one does not apply to the
  quantity shown: see {ref}`cp-phase`;
* the badges and the cells' order (*badges: noise, worst first, 2
  outlined*): see {ref}`cp-badges`;
* *solutions in order* when the time axis is not clock time: see
  {ref}`cp-time-axis`;
* *Esc: back to the grid* while a cell is open: see {ref}`cp-cell`.

While the pointer is over a control, its description takes this line's
place.

## What is plotted

(cp-table)=

### The table

The Data drawer's top lists what the table is: its type (and CASA's name
for it when that differs, such as *Fringe Jones*), how many antennas and
spectral windows it has, its receptors (by polarization when the table's
spectral windows say which: R and L, X and Y; otherwise *pol_0*, *pol_1*),
its reference antenna when it records one, the time its solutions cover,
and how many solutions it holds and how many of those are flagged. A table
read on a remote kernel ({ref}`remote-calplot`) says on which computer.

`calplot` reads the table itself, without CASA (with
[arcae](https://github.com/ratt-ru/arcae)); it also opens a calibration
table saved as a Zarr store by `cubevis.xarray.caltab`.

(cp-open)=

### Opening another table

**Open…** (Data drawer, under the table) opens a row: a path, a list of
what is in a folder, **Open** and **Cancel**. The list starts in the
table's folder, read where the table is read (the kernel's computer for a
table on a remote kernel): calibration tables (◇), measurement sets (◆)
and folders. Click a folder to enter it, ↑ .. to go up, and a table or a
measurement set to put its path in the field; a double click, **Open** or
Enter opens it.

A calibration table opens in calplot, a measurement set in visplot, each
in a new tab, with this window's theme and preferences (not its antennas,
windows, view or reference antenna, which belong to this table); this tab
stays open. A table on a remote kernel: the new one reads on the same
kernel, with no new connection. Data already open in one of the tabs is
not opened twice. `calplot()` returns when the last of its tabs is closed.

visplot's **Open MS…** lists calibration tables too, and opens them in
calplot the same way.

Opening another table is offered where calplot has its own tab (the
`calplot` task), not in a notebook cell (`calplot.notebook`): there, run
`calplot` in another cell.

(cp-views)=

### Views

A table opens with the first view of its type. The others are in the
View drawer, under **Quantity**, and on the toolbar's **Quantity** chip
(◀ ▶, keys ↑ ↓). A view is either a **grid**, one small plot (a *cell*)
per antenna, or **one plot** of every antenna selected.

| Type | Views (the first opens) |
|---|---|
| G, T | Phase against time (an opened cell shows amplitude below it); amplitude against time; phase, and amplitude, against time with the antennas overlaid in one plot; SNR against time |
| B | Amplitude against frequency (an opened cell shows phase below it); phase against frequency; SNR against frequency |
| K | Delay by antenna, one plot: every solution of every antenna, side by side per window and receptor around the antenna's place; delay against time, a grid; SNR |
| Fringe | Delay, rate, phase, dispersive delay and SNR, each against time |
| Tsys | Tsys against time; against frequency when the table has channels |
| Accor | Amplitude against time |
| Another type | Each stored parameter by antenna, one plot per parameter; then each against time, as a grid |

In a grid the receptors are colored (the legend is the same for every
cell); in a plot of antennas overlaid each antenna has a color. Units are
the table's, made readable: phase in degrees, delay in ns, a fringe
rate in Hz with the prefix its values need (mHz).

(cp-stepping)=

### Stepping: Quantity, SPW, Ant

The toolbar's chips say what is plotted; their ◀ ▶ step it.

* **Quantity** ◀ ▶ (↑ ↓): the previous or next view of this type,
  wrapping round at the ends.
* **SPW** ◀ ▶ (`[` `]`): one spectral window at a time. From all windows,
  ▶ shows the first and ◀ the last; then each step moves to the next.
* **Ant** ◀ ▶ (← →): one antenna at a time, in the same way. A single
  antenna is shown as a cell opened ({ref}`cp-cell`): one plot, which
  can be flagged; **Esc** goes back to the antennas shown before.
* **A** shows all antennas and windows again.

The Data drawer's ◀ ▶ do the same as the chips'.

(cp-selection)=

### Antennas and spectral windows

In the Data drawer, tick the antennas and windows to show. None ticked
and all ticked both mean all. Each antenna ticked is one cell, in the
table's order (or the badge's: see {ref}`cp-badges`); the windows ticked
share each cell. One antenna ticked alone is shown as a cell opened
({ref}`cp-cell`), not as a grid of one cell.

**All antennas and windows** ticks everything again, and closes an
opened cell.

(cp-grid)=

### The grid: rows, columns, scale, pages

The grid has as many cells as fit about squarely (at most 6 × 6; with
more antennas than that, the rest are on further pages). In the View
drawer, **Rows** and **Cols** set its shape and **Scale** whether the
cells share their axes (**common**: one scale, so cells compare at a
glance) or each has its own (**per cell**: each antenna's detail).

The toolbar's ⏮ ◀ ▶ ⏭ (PgUp, PgDn) move between pages. To save them as
PNG files: {ref}`cp-save`.

Drag in a cell to zoom; with a common scale every cell follows. The line
under the grid describes the solution nearest the pointer: antenna,
receptor, window, time (or frequency and channel), the value with its
error when the table has meaningful errors, the scan, and the reference
antenna of that solution.

(cp-cell)=

### A cell opened

Click a cell to see that antenna alone in one plot drawn with Bokeh's own
glyphs: hovering over a solution describes it, the toolbar zooms and
pans, and its Flag and Unflag flag solutions ({ref}`cp-flagging`). Showing
one antenna any other way (Ant ◀ ▶ or ← → from the grid, one antenna
ticked, `antenna=` with one name) opens it the same way: a grid cell is a
picture, with nothing in it to pick. For G and T tables the amplitude is shown below the phase, for B
the phase below the amplitude.

While a cell is open, the **Ant** ◀ ▶ (← →) step to the next antenna;
ticking several antennas in the Data drawer shows them together, each in
its own color. **◀ Grid**, **Esc** or **G** go back to the grid and the
antennas it showed.

One plot holds at most 50,000 solutions; beyond that it says so, and
fewer antennas or windows must be chosen.

(cp-flagged)=

## Flagged and missing solutions

Two different things can leave a gap in a plot:

* **Flagged**: the table has the solution, marked bad. Flagged solutions
  are hidden, and a line breaks where one was. **Show flagged
  solutions** (Flag drawer) draws them as crosses on the same scale:
  gray for flags in the table, magenta for flags made here and not yet
  written. An antenna whose solutions are all flagged has an empty cell
  marked *all flagged*.

(cp-missing)=

* **Missing**: the table has no solution at all for that antenna at a
  time when other antennas in the same window have one (the solver did
  not converge, or the antenna was not there). Nothing is drawn, the line
  breaks there instead of joining across, and with the pointer there the
  line under the grid says *no solution*.

A line also breaks where the time to the next solution is more than three
times the usual step: a change of scan.

Some tables have solutions at different times for each antenna (Tsys):
there, "missing" has no meaning, and only the last rule breaks a line.

(cp-flagging)=

## Flagging solutions

Flags are made in one plot: open a cell (click it, or step to one
antenna with Ant ◀ ▶ or ← →), or use a view that is one plot (K's delay
by antenna). In the plot's toolbar choose
**Flag** or **Unflag**, then

* **drag a box**: the solutions drawn inside it, in both directions,
  are taken -- on phase against time, only those whose phase is inside
  the box, not every solution in that time range;
* or **click a solution**: the one drawn nearest the pointer (within a
  few pixels), and any drawn on the same spot. There is no tool for
  this in the toolbar: a click flags while Flag or Unflag is chosen,
  and does nothing otherwise.

A flagged solution disappears from the plot, and its line breaks there.
To see the flags and unflag one, tick **Show flagged solutions** in the
Flag drawer: flags in the table are gray crosses, flags made here and not
yet written magenta ones; Unflag on them takes them back.

What a flag takes is fixed when it is made: the solutions themselves (by
time, antenna, window, receptor and channel), not the box. Changing the
view afterwards (another reference antenna, unwrapped phase) does not
change what a pending flag means. A flag on a receptor ratio or
difference takes both receptors; on a delay drawn as phase across the
band, the delay solution.

Nothing is written to the table until **Write flags** (Export / commit).
The grid shows the pending flags too.

(cp-flag-reach)=

### Flag reaches

What a flag takes besides the solutions drawn, as in AIPS's EDITA. Each
stays as set until changed; the note above them says what a flag now
takes. All are off at the start unless **Save my defaults…** kept others
(or `flag_reach=` names them).

| Reach | A flag also takes |
|---|---|
| All receptors | the other receptor(s) of each solution |
| All spectral windows | the solution of the same time in every window |
| All antennas (at those times) | every antenna's solution at those times |
| All channels | the whole spectrum of each solution (B, and Tsys with channels) |

"The same time" is each antenna's own nearest solution: windows' times
can differ by a fraction of a second, and some tables (Tsys) have times
for each antenna. A solution counts when it is nearer than 0.4 of that
antenna's shortest step between solutions in that window, so the next
solution interval is never taken. Reaches a table cannot use (one
receptor, one window, one channel) are not offered.

(cp-flag-reason)=

### Reason

Text stored with each flag made from now on: it is in a saved flag file
and in the description of the pending flags.

(cp-flag-undo)=

### Undo, Redo, Clear, and the flag bar

The flags made since the last write are a list of operations. **Undo**
(U) takes back the last, **Redo** (Shift+U) puts it back, **Clear** drops
them all (Undo brings them back). The bar's last line counts the
operations and the solutions they flag and unflag.

The flag bar under the plots shows while Flag or Unflag is chosen, or the
Flag drawer is open; its 📌 (or B) keeps it shown.

(cp-flag-export)=

### Export / commit

What to do with the pending flags; nothing happens until **Go**.

* **Save flags as JSON**: the operations, with their reasons, as a file
  that can be loaded again (on this table, or the same table opened
  again).
* **Load flags from JSON**: a saved file's operations, added as pending.
  The files in the working directory and next to the table are listed.
* **Write flags to the table**: asks first. The table's `FLAG` column
  gets the pending flags; what it had is saved in a backup next to the
  table (`.npz`), and the table is read back to check. Then the list is
  empty.
* **Restore flags from a commit backup**: puts back what a write
  replaced (asks first). Pending flags are kept. Only values still as
  that write left them go back: a later write of the same solutions
  (from another window, say) is kept, and the message counts them.
* **Recover autosaved flags** (a table read on a remote kernel): pending
  flags are copied to this computer after each change, in case the
  kernel is lost.

(cp-flag-elsewhere)=

#### The same table flagged in another window

A table can be open with pending flags in two windows that are not one
window group: two `calplot(...)` calls, two notebook cells, two
computers. calplot keeps that safe and says so:

* **A Write keeps what was written elsewhere.** Before writing, calplot
  looks at the table; if another window wrote it since, it takes the
  table's flags again and applies this window's operations on top. Where
  both changed the same solution, this Write (the last) wins; its
  message says how many flags had been written elsewhere and how many it
  changed back.
* **The counts are against the table as it is.** Whenever calplot counts
  pending flags (the Flag drawer, Describe pending flags, a Write), it
  first looks for a write elsewhere, so a solution already flagged there
  is no longer counted as pending here.
* **Another window with pending flags is named.** A window with pending
  flags leaves a small file beside the table
  (`<table>.cubevis_flagging_….json`), and removes it when its flags are
  written or emptied, or it closes. Another window's first flag on the
  table then says who else has pending flags on it, and the Flag drawer
  shows "also pending in another window". The file of a window that
  ended without removing it is ignored after three minutes. No file is
  written where the table's folder cannot be written (where flags
  cannot be written either).

(cp-flag-report)=

### Describe pending flags

A page in a new tab (allow pop-ups for the page if the browser blocks
it) describing what is pending:

* what is pending and what a new flag now reaches, and that nothing is
  written yet;
* when the table is flagged elsewhere ({ref}`cp-flag-elsewhere`): the
  other windows with pending flags on it, how many flags were written
  elsewhere since it was opened here, and which of them this window's
  operations change back;
* each operation in order: flag or unflag, its reason and reach, how it
  was made (a box or a click, on which quantity and view), how many
  solutions it took, and the solutions themselves, per antenna, window
  and receptor, with their channels and times (UTC);
* **Python that repeats them**: the same operations applied in order to
  the table's flags with `CalTableReader.apply_flag_deltas`, which gives
  the flags this session has; its last line, commented out, writes
  them (`commit_flags`: backed up, read back).

(cp-time-axis)=

## The time axis

**Clock time** draws each solution at its time. In observations whose
scans are short and far apart (VLBI calibrators), most of such an axis is
empty.

**Solutions in order** draws each solution at its time's place among all
the table's solution times instead: the first time is 0, the next 1, and
so on. The empty time between scans goes, and thin gray lines mark where
the scan changes. The line under the grid still gives each solution's
clock time.

(cp-badges)=

## Badges, outlines and worst first

**Badge** (View drawer, *Cells*) puts a number in each cell's top right
corner: a statistic of the solutions the cell shows (the unflagged ones),
line by line (each window, receptor and channel against time, or each
window, receptor and solution time against frequency):

* **noise** (σ) — the RMS of the differences between one solution and
  the next, divided by √2. For solutions that only scatter at random it
  is their standard deviation; a slow drift or the shape of a bandpass
  changes it hardly at all, so it finds the noisy antenna. Phase steps
  are taken around the circle (179° to −179° is 2°).
* **spread** (±) — the RMS about each line's mean (for phase, its
  circular mean). Drifts and shapes count: it finds the antenna whose
  solutions wander most.
* **% flagged** — the share of the cell's solutions that are flagged.
* **median SNR** — offered when the table records SNR.

A cell whose statistic is far beyond the others', on the worse side
(high noise, spread or flagging; low SNR), gets an **orange outline**:
more than three robust standard deviations from the median of the
antennas shown (1.4826 × the median absolute deviation), and at least 5
percentage points (% flagged) or 10% of the median (the others) away from
it. Values on the better side are never outlined.

**Worst first** orders the cells by the badge's statistic, the worst on
page 1; antennas without a value come last. Clicking a cell still opens
the right antenna. The order applies to the antennas ticked.

Which to use: *noise* to find a bad receiver or a low-SNR antenna;
*spread* to find a drifting one; *% flagged* to see where the solver
failed; *median SNR* where the table has it.

(cp-save)=

## Saving PNG files

**Save PNG…** (View drawer, *Save*) opens a row: the file name, **This
page** or **All pages**, and **Save**. The files are written where Python
runs (as visplot's Export PNG writes them): on the computer where calplot
was started, also when the table is read on a remote kernel. Each page is
written as the window shows it: the cells at their size, the
zoom, the badges and outlines. Each file is headed by the table, its type
and the view, and the status line is under the cells. A cell opened, or a
view of one plot, is saved as that one plot.

The file name is a pattern. These names in braces are replaced:

| | |
|---|---|
| `{table}` | the table's file name (`tl016b.bpass`) |
| `{view}` | the view, short: `amplitude-frequency`, `delay-antenna`, `phase-time-overlaid` |
| `{page}` | the page's number, `01`, `02`, … (`{page:03d}`: `001`) |
| `{antenna}` | one antenna to a file, its name in the file name |
| `{spw}` | each spectral window in files of its own, its id in the name |

It starts as `{table}-plots/{view}-page{page}.png`: a table's pictures
collect in a folder of their own (made if need be), one name per view, so
saving another view does not write over the first. A relative name is
taken from the folder Python runs in; the line above the status line says
which files were written. With `{antenna}` and **This page**, each
antenna on the page has a file. Without `{page}` or `{antenna}`, several
pages are named `…-page01.png`, `…-page02.png`.

`calplot(..., plotfile=...)` writes the same files without the window:
{ref}`writing-png-files`.

(cp-defaults)=

## Save my defaults

**Save my defaults…** (View drawer, *Save*) keeps, for the next calplot,
the theme (Light / Dark), the file name in Save PNG…'s row and the Flag
reaches (Flag drawer) as they are set. **Save to**
starts as the preferences file in use: your own,
`~/.config/cubevis/prefs.json` (shared with visplot and interactive clean,
each in its own part of it), or the one given by `prefs=` or
`$CUBEVIS_PREFS`. Only what differs from the defaults is written. A file
other than your own is read only when it is named (`prefs=` or
`$CUBEVIS_PREFS`), and the message after saving says so.

An argument to `calplot` (`theme="light"`, `flag_reach="receptors"`) still wins over a saved
default; `prefs=False` starts from the built-in defaults.

## Phase and receptors

(cp-phase)=

### Wrapped or unwrapped

Phases are shown in −180° to 180° (**Wrapped**). **Unwrapped** adds or
takes away whole turns so that each line changes smoothly: along time, or
along frequency for a bandpass. It uses the unflagged solutions; a
flagged one moves with the one before it. With unwrapped phases the axis
is no longer fixed at ±180°.

(cp-refant)=

### Relative to another antenna

A calibration solves for each antenna's phase relative to one reference
antenna, whose own phase is set to zero. **Relative to** shows the table
as if it had been solved with another antenna as the reference: each
solution less that antenna's at the same window, time, receptor and
channel. Phase is wrapped again to ±180°.

* It applies to phase and to its slopes, delay, rate and dispersive
  delay. Amplitude, Tsys and SNR do not depend on the reference; with
  one of those shown, the status line says the option does not apply.
* Where the chosen antenna has no solution, there is no point; where its
  solution is flagged, the point is flagged.
* The result agrees with solving again: for the simulated set, the
  phases of a table solved with antenna 0 and taken relative to W08
  match those `gaincal` gives with W08 as the reference
  (`refantmode="strict"`) to within 0.0001°.

(cp-receptors)=

### Receptors

A table with two receptors (R and L, or X and Y) shows both, colored.
**R / L** (the names are the table's) shows the two as one:

* **amplitude**, Tsys and SNR as their **ratio**, R/L (unitless);
* **phase**, delay, rate and other quantities as their **difference**,
  R − L (phase wrapped to ±180°).

Only solutions where both receptors have a value are shown; if either is
flagged, the result is.

## Keys

| Key | What it does |
|---|---|
| ← → | previous / next antenna |
| `[` `]` | previous / next spectral window |
| ↑ ↓ | previous / next quantity |
| PgUp PgDn | previous / next page of the grid |
| A | all antennas and windows again (and back to the grid) |
| Esc, G | back to the grid from an opened cell (Esc closes a drawer first) |
| D, V, F | open or close the Data, View, Flag drawer |
| U, Shift+U | undo, redo the last flag |
| B | pin or unpin the flag bar |
| ? | the entry for what the status area shows; with nothing marked, the list of keys |

The keys act while the pointer is over the window (in a notebook, over
the cell), and never while typing in a field.
