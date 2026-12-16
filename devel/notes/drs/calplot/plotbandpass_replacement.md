# Replacing plotbandpass: what calplot and visplot need

*2026-12-16, branch `calplot` at `d5b4af00`. Companion to
`calplot_c1_proposal.md` (section 9 there) and to
`devel/docs/gridplot/grid_and_calplot_plan.md` (section 25).*

Confidence markers as in the proposal: **[doc]** from plotbandpass's task
page (CASA, latest), **[code]** read in this repository at `d5b4af00`,
**[data]** read from the TL016B tables, **[recall]** not re-checked.

---

## 0. Short answer

1. **Most of plotbandpass falls inside C1 as already planned**: per-antenna
   and per-SPW grids, amplitude/phase/both, channel or frequency, overlay
   in colors, show flagged, points and lines, PNG pages. About 20 of its
   49 parameters need nothing beyond what C0 built and C1 plans, and
   another 7 are small additions to C1 (section 2).
2. **Six things are new**, in rough order of size:
   - **Atmosphere curves** (`showatm`, `showtsky`, `showimage`, `pwv`,
     `lo1`): the largest piece. It needs an atmosphere model and the MS's
     weather and receiver tables. Build it once, shared with visplot (plotms
     has the same switches), behind an engine protocol with CASA's
     `atmosphere` tool as the first engine, as section 7.2 of the proposal
     does for calibration.
   - **Bandpass diagnostics** (`channeldiff`, `edge`, `resample`,
     platforming): a derivative view, MAD outlier finding, platforming
     detection, and a returned result.
   - **Comparing tables** (`caltable2`, `caltable3`, `zoom='intersect'`):
     plan C3, moved forward.
   - **BPOLY tables**: not read today **[code]**; they need reading and
     evaluating at channel frequencies.
   - **A link to the MS** (`vis`, `parentms`): basebands, the atmosphere
     and the image sideband come from the MS. The cal table's
     `SPECTRAL_WINDOW` subtable has no `BBC_NO` **[data]**.
   - **Small items**: dB, solution-time grouping with a threshold,
     solution-time index selection, `chanrange` autoscaling, `showfdm`
     marks, sequential file names. Output is PNG only: `buildpdf` is
     not carried over (decided 2026-12-16).
3. **visplot needs two things for this**, and both are things plotms
   parity needs anyway: the **atmosphere overlay** on spectrum panels, and
   the **overlay layer** of proposal section 7.1 (a line on a second y
   axis), which the atmosphere curve also uses. With the on-the-fly
   calibration of proposal section 7.2, visplot also gives the check
   plotbandpass cannot: the bandpass calibrator's spectrum after the
   bandpass is applied.
4. **Data are the hard prerequisite.** Every table we have is VLBA. A
   replacement for plotbandpass is judged on **ALMA** B and Tsys tables
   (TDM and FDM windows, four basebands, Tsys per scan) with their MS. That
   data set is needed before P1 (section 4).
5. **A compatibility wrapper** `plotbandpass(...)` that maps its
   arguments onto calplot and writes the same file names would let scripts
   (and, if it uses plotbandpass, the ALMA pipeline **[recall]**) switch
   without rewriting.

---

## 1. What plotbandpass is

A task that plots B, BPOLY and Tsys tables: one plot per antenna and SPW,
several to a page, with overlays of times, antennas, SPWs or basebands, a
second and third table for comparison, atmospheric curves, and channel-
derivative diagnostics for ALMA's correlator artifacts ("platforming")
**[doc]**. It writes PNGs per antenna and SPW and can bind them into a PDF
**[doc]**.

---

## 2. Parameter by parameter

Owner: **C** calplot, **V** visplot, **S** shared code
(`toolbox/gridplot`, or a new shared module). Status: **built**, **C1**
(already planned for C1), **new** (section 3 gives the stage).

### 2.1 Input and selection

| Parameter | Meaning **[doc]** | Owner | Status / what is needed |
|---|---|---|---|
| `caltable` | B, BPOLY or Tsys table | C | B and Tsys: **built** (C0). **BPOLY: new** (P1): read the polynomial columns, evaluate at channel frequencies (`CalTableReader.evaluate`, as for K) |
| `antenna`, `field`, `spw` | Selection by name or index | C | **built** in `CalTableReader.read` |
| `poln` | Polarizations to plot | C | **built** (receptor selection) |
| `scans` | Scans to show | C | **built** (scan selection) |
| `timeranges` | Solution times by index, first is 0 | C | **new, small** (C1): select by solution-time index, after grouping (next row) |
| `solutionTimeThresholdSeconds` | Gap within which solutions count as simultaneous | C | **new, small** (C1): each SPW has its own time axis in the tree **[code]**, so times have to be grouped across SPWs before "solution *n*" or overlay by time means anything. A reader method returning solution-time groups, with this tolerance |
| `basebands`, `showBasebandNumber` | Select and label by baseband | C | **new** (P1): needs `BBC_NO`, which is in the MS's `SPECTRAL_WINDOW`, not the cal table's **[data]**. Needs the MS link |
| `vis`, `parentms` | The MS, if it differs from the one the table names; the parent before a split | C | **new** (P1): an optional MS beside the table (`vis=`), defaulting to the table's `MSName` keyword **[data]**. Opened read-only with arcae for SPW, baseband, weather and receiver information |

### 2.2 What is plotted

| Parameter | Meaning | Owner | Status / what is needed |
|---|---|---|---|
| `yaxis` `amp`, `phase`, `tsys` | Quantity | C | **C1** |
| `yaxis` `both` | Amplitude and phase together | C | **C1**: the Side layout, amplitude and phase panels from one selection (proposal 3.4 already makes G open this way) |
| `yaxis` …`db` | Amplitude in dB | C | **new, small** (C1): a quantity transform, 20·log₁₀ for gain amplitude, 10·log₁₀ for Tsys. *To check which plotbandpass uses* |
| `phase` | y limits of the phase panel with `both` | C | **C1**: per-panel y range |
| `xaxis` `chan`, `freq` | Channel or frequency | C | **C1** (reader has both) |
| `plotrange` | Fixed limits | C | **C1** (task argument, as visplot's) |
| `chanrange`, `chanrangeSetXrange` | Autoscale y on a channel range; optionally also set x | C | **new, small** (C1): "autoscale on channels …" in the View drawer. Edge channels otherwise set the scale for the whole band |
| `showflagged` | Show flagged solutions | C | **C1** ("Show flagged", proposal 3.5) |
| `showpoints`, `showlines`, `markersize` | Points, lines, size | S | **C1**: the point-and-line rasterizer (proposal 4.2) |

### 2.3 Layout and overlay

| Parameter | Meaning | Owner | Status / what is needed |
|---|---|---|---|
| `subplot` (11–81, 22, 32, 42) | Rows × columns | S | **built** (grid rows and columns) |
| `overlay='antenna'` | All antennas in one frame | C | **C1**: the overlay view, color by antenna |
| `overlay='spw'` | All SPWs in one frame | C | **C1**: color by SPW, on one frequency axis |
| `overlay='time'` | All solution times in one frame | C | **new, small** (C1): color by solution-time group (2.1). Tsys's usual view |
| `overlay='time,antenna'` | Times and antennas together | C | **new, small** (C1): color by antenna, one line per time. A two-key color rule: the palette over one key, the line break over the other |
| `overlay='baseband'` | All SPWs of a baseband in one frame | C | **new** (P1): needs basebands (2.1) |
| `showfdm` | On a TDM window, mark where the FDM windows lie | C | **new, small** (P5): classify windows from the MS (channel count and width), draw spans on the x axis |

### 2.4 Comparison

| Parameter | Meaning | Owner | Status / what is needed |
|---|---|---|---|
| `caltable2` | A second table (B or BPOLY) over the first | C | **new** (P2): plan C3, moved forward. Two readers, one grid; the second in a lighter or dashed style; difference and ratio as extra views (plan 9.4 item 3 already wanted them) |
| `caltable3` | A third (BPOLY) | C | **new** (P2): N tables, not just 2 |
| `zoom='intersect'` | Zoom to where the tables overlap | C | **new, small** (P2) |

### 2.5 Diagnostics

| Parameter | Meaning | Owner | Status / what is needed |
|---|---|---|---|
| `channeldiff` | Plot amplitude derivatives; also the sigma for outliers, which are logged; the task returns a dictionary by antenna, SPW, time range and polarization | C | **new** (P3): a "first difference along frequency" view (already in proposal 3.3 from H5plot), outliers beyond *n* MADs marked on the plot and listed, and a returned result from the task. Cell badges (plan 9.4 item 8, in C1) can show the count |
| `edge` | Edge channels ignored when finding outliers | C | **new, small** (P3) |
| `resample` | Channel expansion for the MAD of the derivative | C | **new, small** (P3). *To check what "expansion" does in the source before copying it* |
| `platformingSigma`, `platformingThreshold` | Find platforming: derivative beyond *n* MADs, or beyond a percent of the median | C | **new** (P3): the same machinery as `channeldiff`, with ALMA's thresholds; mark the step on the plot |

### 2.6 Atmosphere

| Parameter | Meaning | Owner | Status / what is needed |
|---|---|---|---|
| `showatm`, `pwv` | Transmission curve for a PWV, `auto` from the data | S | **new, large** (P4), section 3.4 |
| `showtsky` | Sky temperature instead | S | P4 |
| `showimage`, `lo1` | Image-sideband curve; LO1 automatic or given | S | P4: needs LO1 from the MS's receiver information **[recall: ASDM_RECEIVER, kept by importasdm with `asis`]** |
| `showatmfield` | Which field's first observation sets the curve, with `overlay='time'` | C | P4 |
| `showatmpoints` | Curve as points | S | P4 |

### 2.7 Output

| Parameter | Meaning | Owner | Status / what is needed |
|---|---|---|---|
| `figfile` | PNGs named `base.antX.spwY.png` | S | **C1e**: `plotfile=` with `{antenna}`, `{spw}` substitution, as visplot's grid already substitutes values |
| `figfileSequential` | `figfile.000.png`, … instead | S | **new, trivial** (C1e): `{page:03d}` |
| `density` | DPI | S | **C1e**: as visplot's export |
| `buildpdf`, `gs`, `convert`, `pdftk` | Pages bound into a PDF with external tools | — | **Not carried over** (Darrell, 2026-12-16): output is PNG only. The wrapper refuses `buildpdf=True` with a message saying so |
| `interactive` | False: run to the end without pausing | C | **built** in spirit: `plotfile=` is headless |
| `debug` | Verbose messages | — | Not carried over (logging) |

---

## 3. The new work, in stages

Numbered P to keep them apart from C (calplot) and A (calibration applied
on the fly).

### 3.1 In C1, at no new stage

Solution-time grouping with a threshold; selection by solution-time
index; overlay by time and by time and antenna; dB; `chanrange`
autoscaling; per-panel y range for `both`. All small, all in the reader
or the views.

### 3.2 P1: the reader catches up (BPOLY, MS link, basebands)

- **BPOLY**: read and evaluate. *To check on a real table: the column
  names and the polynomial's variable and frequency scaling*
  **[recall: Chebyshev in a normalized frequency, amplitude and phase
  separately]**.
- **`vis=`**: an optional MS opened with arcae, read-only, for
  `SPECTRAL_WINDOW` (`BBC_NO`, channel count and width), `WEATHER`, and
  ALMA's ASDM subtables where present. Defaults to the table's `MSName`
  keyword **[data]**, resolved beside the table.
- **Basebands**: `CalInfo` gains a baseband per SPW when the MS gives
  one; selection and overlay by baseband.
- **Exit**: ALMA B and Tsys tables (section 4) read and drawn per
  baseband, and BPOLY evaluated equal to `applycal` with that table.

### 3.3 P2: comparison (plan C3, moved forward)

N tables of a type in one grid: overlay, difference, ratio, and
`zoom='intersect'`. Tables may differ in solution times and channels;
difference and ratio need a stated rule (nearest solution time, same
channel frequencies, else refuse).

### 3.4 P4: atmosphere, shared with visplot

Proposed shape, as for calibration in proposal section 7.2:

| Piece | What |
|---|---|
| `cubevis/atmosphere/` | No Bokeh, no CASA at import. casatools is used only inside the CASA engine, to compute the model; everything read from the MS is read with arcae (the data access rule, proposal section 7.2) |
| `AtmosphereModel` (protocol) | `transmission(freqs, pwv, airmass, weather)` and `sky_temperature(...)`, as arrays |
| `resolve_model(name)` | `"ATM"`: Pardo's ATM library built as a package of its own, without casatools (the default once it exists; section 3.4.1). `"CASA"`: casatools' `atmosphere` tool, which wraps the same library **[code]**. Any other NAME: a module `_atm_NAME` |
| Inputs from the MS, read with arcae | PWV (`auto`): **[recall: ALMA keeps it in ASDM_CALWVR or the WEATHER table]**; temperature, pressure and humidity from `WEATHER`; elevation from the pointing or the field and time; LO1 for the image sideband |
| Drawing | The overlay layer of proposal 7.1: a line on a second y axis (percent transmission, or K), drawn with native glyphs in single panels and by the rasterizer in grid cells |

Used by calplot (B and Tsys against frequency) and by visplot (any
amplitude-against-frequency panel), which is plotms's `showatm`,
`showtsky` and `showimage` **[doc, proposal section 7]**.

Exit: curves match plotbandpass's on the same ALMA table and PWV, within
plotting precision.

#### 3.4.1 An engine without casatools (2026-12-16)

Darrell asked whether the atmosphere can be had without casatools' C++,
and what AstroVIPER and RADPS do.

**What plotbandpass calls** **[code, casa6 `task_plotbandpass.py`]**:
casatools' `atmosphere` tool. It calls `initAtmProfile` with the MS's
ground temperature, pressure and humidity, the antenna's height and
"mid-latitude winter". It then calls `initSpectralWindow` with at most
512 channels (`MAX_ATM_CALC_CHANNELS`) and `setUserWH2O` with the PWV,
and reads back the dry and wet opacity and the sky temperature.
Transmission is exp(−airmass · (dry + wet)). The image sideband is the
same curve at 2·LO1 − f.

**What that tool wraps** **[code, `casatools/src/code/atmosphere/ATM`]**:
Pardo's **ATM** library. It is about 25,000 lines of C++ that use **only
the C++ standard library** (no casacore), under the **LGPL 2.1**. Its
spectral-line catalogue is compiled into `ATMRefractiveIndex.cc`, and its
own tests are in `ATM/test`.

**Not this**: `air_casawvr` and `bnmin1`. They are libAIR, the model of
the 183 GHz water line that `wvrgcal` fits to ALMA's water-vapor
radiometers, and the minimizer it uses. libAIR does not compute the
broadband transmission and sky temperature that plotbandpass and plotms
draw.

**AstroVIPER** **[code, `casangi/astroviper` at `219a942`]** has no
model. Its `find_continuum` takes `atmospheric_transmission` and
`atmospheric_sky_temperature` as inputs, documented as "as CASA's
atmosphere model gives it for the observation". So the same question is
open there. A casatools-free ATM would serve AstroVIPER's caller as well
as calplot and visplot. No RADPS code for this was found.

**What the inputs do** (measured with casatools 6.7.6, ATM 1.0.0;
`devel/tools/calplot/atm_sensitivity.py`; PWV 1 mm, airmass 1.2; the
largest change over the band):

| Input changed | ALMA B3 | B6 | B7 | B9 | VLA Q |
|---|---|---|---|---|---|
| Ground temperature ±15 K: transmission / sky temperature | 0.032 / 4 K | 0.019 / 3 K | 0.039 / 13 K | 0.048 / 15 K | 0.020 / 2 K |
| Pressure ±10 mbar | 0.007 / 2 K | 0.002 / 0.5 K | 0.008 / 2 K | 0.007 / 2 K | 0.006 / 1.5 K |
| Humidity 5 % or 60 % (PWV held) | 0.000 | 0.000 | 0.002 / 0.6 K | 0.002 / 0.4 K | 0.000 |
| Atmosphere type (tropical, summer, winter) | 0.005 | 0.016 | 0.014 | 0.024 | 0.001 |
| PWV: wet opacity scaled from 1 mm, against computed at 0.7, 1.5, 3 mm | 0 | 0 | 0 | 0 | 0 |

- **Wet opacity is exactly proportional to PWV** in ATM: `setUserWH2O`
  scales the water profile. PWV needs no grid.
- **Ground temperature matters most.** A table computed at a site's
  typical conditions would differ from plotbandpass by up to 0.05 in
  transmission and 15 K in sky temperature on a cold or warm night.
  That would show on a 0 to 1 scale. Pressure and humidity matter far
  less.
- **Speed**: about 0.9 s for 512 channels and 0.1 s for 64, a call. One
  call per SPW and scan, cached, is enough.

**Ways to have it without casatools:**

| Way | What | Match with plotbandpass | Cost |
|---|---|---|---|
| **A. ATM as a small package of its own** | Build the ATM sources unchanged into a Python extension (nanobind or pybind11, a few hundred lines of binding), with wheels from cibuildwheel. No casacore, no casatools. Bind only what plotbandpass uses (profile, spectral window, PWV, dry and wet opacity, sky temperature) | Exact: the same source | S–M. A C++ build, but the simplest one at NRAO: the standard library only. Its own repository and release, usable by AstroVIPER and RADPS too |
| B. ATM ported to numpy | Port the part used: profile (`ATMProfile`), absorption (`ATMRefractiveIndex`, `ATMRefractiveIndexProfile`) and the sky temperature (part of `ATMSkyStatus`), about 10,000 of the 25,000 lines; vectorized over frequency | To a tolerance, checked against A or casatools over all bands | L. The catalogue and line shapes have to be carried over exactly; a port is also under the LGPL |
| C. Tables made with ATM | Dry and wet-per-mm opacity and sky temperature, per site, on a grid of ground temperature and pressure; interpolated with numpy | Within about 0.005 if the grid covers temperature well; the sky temperature is the hard part, since it is not linear in PWV | M, plus tens of MB of data for ALMA's 35–950 GHz at a resolution that keeps the ozone lines |
| D. Another model | `am` (SAO, C, free use with credit), or PyRTlib (pure Python, built for weather radiometry) | Different physics, so the curves differ from plotbandpass's | — |

**Recommendation: A**, with the engine protocol unchanged.

*Decided (Darrell, 2026-12-16)*: A, with a **pybind11** interface,
accepted as the first engine without enthusiasm for the C++ dependency.
So the binding is kept to the calls plotbandpass makes (profile, spectral
window, PWV, dry and wet opacity, sky temperature). That way a numpy port
(B) can replace it behind `resolve_model` without anything above
noticing, if a port is ever made.

- `resolve_model("ATM")` is the standalone package and the default when
  it is installed.
- `"CASA"` is casatools' tool, for checking A against it. A test compares
  the two over every ALMA band and the VLA's.
- `_atm_NAME` stays open for B, C or `am` later.

A is the only way that matches plotbandpass exactly without casatools.
Its build has no dependency beyond a C++ compiler. It is the piece
AstroVIPER's `find_continuum` also lacks, so it is worth proposing as a
shared package (casangi) rather than a cubevis module. B remains possible
later, behind the same protocol, if a compiled wheel becomes a burden.

**Inputs from the MS, read with arcae** (as plotbandpass reads them
**[code]**): PWV from `ASDM_CALWVR` (`water`, by time and antenna), else
`ASDM_CALATMOSPHERE`, else the ASDM's `CalWVR.xml`; ground weather from
`WEATHER`; the site's height from `ANTENNA` positions; elevation from the
field direction and time (astropy); LO1 from `ASDM_RECEIVER`.

### 3.5 P3: diagnostics

Derivative along frequency; MAD with `edge` and `resample`; outliers
beyond `channeldiff` sigma; platforming by sigma or percent of median.
Shown as a view, marked on the plot, counted in cell badges, and returned
from the task as a dictionary keyed like plotbandpass's (antenna, SPW,
time range, polarization, then amp or phase), so scripts that read it
keep working.

Exit: the same outliers and platforming flags as plotbandpass on the
ALMA tables.

### 3.6 P5: output and compatibility

Sequential names; `showfdm`; and the wrapper:

```python
plotbandpass(caltable="uid.B", overlay="antenna", figfile="bp")
# -> calplot(caltable="uid.B", layout="grid", color_by="antenna",
#            plotfile="bp.ant{antenna}.spw{spw}.png", ...)
```

Arguments with no counterpart (`buildpdf=True` among them) are refused
with a message, not ignored.

Exit: a script of plotbandpass calls produces the same set of file names
and the same plots.

### 3.7 Order

| Stage | Needs | Size |
|---|---|---|
| C1 items of 3.1 | C1 | S |
| P1 reader | C1a; the ALMA data | M |
| P2 comparison | C1c | M |
| P3 diagnostics | C1c | M |
| P4 atmosphere | P1 (MS link); proposal 7.1 overlay layer; the standalone ATM package (3.4.1) | L |
| P5 output, wrapper | C1e, P2–P4 | S–M |

P2 and P3 are independent of each other and of P4. P4 is the one to
schedule with visplot in mind, since plotms parity wants it too.

---

## 4. Data needed

- **An ALMA data set with its tables**: B (and ideally BPOLY), Tsys per
  scan with channels, TDM and FDM windows, four basebands, and the MS
  with `WEATHER` and the ASDM subtables, so `showatm` and `showimage` can
  be checked. A CASA guide data set with a calibration script would let
  `devel/tools/calplot/` remake the tables, as `tl016b_caltables.py`
  does. *Darrell to choose; the plan's earlier note names the ALMA
  Antennae Band 7 guide, which ships a Tsys table.*
- **plotbandpass's own output on that data**, for comparison (PNGs and
  the `channeldiff` dictionary). Made once with CASA 6.7.

---

## 5. Not established in this session

- Whether the ALMA pipeline calls plotbandpass, and with which
  arguments. If it does, the wrapper's first target is that call.
- Which dB scale plotbandpass uses for amplitude and Tsys.
- What `resample` does exactly, and how `pwv='auto'` finds PWV.
- Whether analysisUtils' newer `plotbandpass3` has features users rely
  on that the task does not (it has more parameters **[recall]**).

## Sources

- plotbandpass task: https://casadocs.readthedocs.io/en/latest/api/tt/casatasks.visualization.plotbandpass.html
- plotms `showatm`, `showtsky`, `showimage`: https://casadocs.readthedocs.io/en/v4.7-v6.1/tasks610/plotms.xml.html
