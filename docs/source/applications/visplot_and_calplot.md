(visplot-and-calplot)=

# visplot and calplot together

*Updated 2026-12-28.*

`cubevis` has two applications for calibration work, and they divide it
along one line: **calplot looks at calibration solutions, visplot looks at
visibilities.** This page says which to use for what, which one changes
which files, and how they work together. How to start each, and what each
control does, are in their own pages: [](visplot_starting.md) and
[](visplot_help.md), [](calplot_starting.md) and [](calplot_help.md).
[`vispanel`](vispanel_starting.md) is one visplot panel on its own.

## Which one to use

| | calplot | visplot |
|---|---|---|
| Opens | a calibration table (G, T, B, K, Fringe, Tsys, …) | a measurement set (MSv2), an MSv4 or a Processing Set |
| Shows | the table's solutions: phase, amplitude, delay, rate, Tsys against time, frequency or antenna, one cell per antenna | the visibilities as rasters and scatter plots: as stored, or calibrated on the fly by tables you name |
| Answers | Are these solutions good? Which antenna jumps, which bandpass is noisy? | Is the data good? Does this calibration make it right? |
| Flags | solutions, in the table | visibilities, in the measurement set |
| Needs CASA | no | only to calibrate on the fly |

A table's solutions are drawn only by calplot, and visibilities only by
visplot. Calibration on the fly ({ref}`vp-onthefly`) is visplot's: it
needs the data, and it is where the *recipe* lives -- which tables, in
which order, and how each is applied (interpolation, field and window
maps, `calwt`), as `applycal`'s arguments or a Cal Library say it.
calplot shows each table as it is stored.

## Who changes what

- **Each application writes only its own kind of file.** calplot writes a
  table's `FLAG` column (with a backup it can restore:
  {ref}`cp-flagging`); visplot writes a measurement set's flags
  ({ref}`cap-flagging`). visplot never writes a calibration table, and calplot
  never writes a measurement set.
- **Data flagged because a solution is flagged** are hidden in visplot's
  calibrated column, as `applycal` would flag them, and drawn in light
  blue with **Show flagged data**. They are not visplot's flags: visplot
  neither unflags nor writes them; to change them, unflag the solution in
  calplot ({ref}`vp-onthefly`).
- **Calibrating on the fly never writes the measurement set.** It works
  on a scratch copy of the selection ({ref}`vp-onthefly`).
- **A file is open once in a window group.** Opening a table or a
  measurement set from a window (calplot's **Open…**, visplot's
  **Open MS…**) that is already open in one of the group's tabs does not
  open it again ({ref}`cp-open`).
- **A table flagged in two places stays consistent.** Two windows that
  are not one group (two `calplot(...)` calls, two notebook cells, two
  computers) can both have pending flags on one table. A Write keeps what
  the other wrote, except where both changed the same solution (the last
  Write wins), and each window says when the other has pending flags too
  ({ref}`cp-flag-elsewhere`). visplot writes only the samples its own
  operations change, so writes from another window to other samples are
  kept too; it does not yet say when another window has pending flags on
  the same measurement set.

## Moving between them

- **From one window to the other.** calplot's **Open…** lists measurement
  sets beside tables, and visplot's **Open MS…** lists tables beside
  measurement sets. Each opens in a new tab of the same window group,
  with the window's theme and preferences, and on the same kernel when
  the data are on another computer ([](remote_kernels.md)).
- **From visplot to a table.** The ↗ on a table's row in visplot's
  **Calibration** drawer ({ref}`vp-calibration`) opens it in calplot. The
  drawer is where the recipe is built: tables added, ordered and set up,
  read from or written to a Cal Library.
- **From a solution to the data it calibrates.** A **Write flags** (or
  a restore) in calplot is seen in every visplot tab of the same window
  group whose applied calibration uses that table: one showing
  **CORRECTED (ON THE FLY)** draws it again by itself, and says so. If
  that tab is busy, has changes not yet plotted, or has a flag proposal
  open, it says to press **Plot** instead. A table only in the
  Calibration drawer's draft does not count until **Plot** applies it.
  Tabs outside the group (another `visplot(...)` call or notebook cell)
  see the change at their next **Plot**.

A typical round:

1. In calplot, find the antenna or time with bad solutions (badges and
   worst-first order point at them: {ref}`cp-badges`), and flag them.
2. **Write flags** in calplot.
3. In visplot, with that table applied and **CORRECTED (ON THE FLY)**
   shown, see what the flags did to the data (drawn again by itself in
   the same window group); compare with DATA.
4. Undo or restore in calplot if it made things worse
   ({ref}`cp-flag-undo`).

## Coming next

- A small journal of what was written (which data, when, how many
  flags), kept per user.
