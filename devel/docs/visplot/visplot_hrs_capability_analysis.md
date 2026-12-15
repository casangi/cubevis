# visplot for HRS: usage, capabilities, test data and uv coverage

*Analysis document, 2026-12-11, against `55-second-ui-refactor` at
`2ec6530`. Written ahead of the first HRS demo (end of January or
beginning of February 2027).*

**Companions in `devel/notes/drs/visplot/`:**
* `hrs_requirements.md`: CASR-385, verbatim.
* `hrs_commissioning_workflow_survey.md`: what the AIPS editors do, and
  what commissioning staff look at.
* `hrs_visplot_plan.md`: milestones H1 to H8 and their state.
* `hrs_h8_consolidation_prep.md` §7: first look at VLBA data
  (`tl016b_sub.ms`).

This document does not repeat those notes. It adds three things:

1. What is now public about the HRS. The survey's §5 listed this as
   unknown.
2. A check of visplot's coverage of HRS use cases after the issue #55 UI
   refactor, including what is still missing.
3. A proposal for a uv-coverage view, the one standard VLBI plot with no
   preset.

Confidence markers follow the survey:
* **[pub]**: a public NRAO/USNO source, cited in §7.
* **[code]**: read from the source at `2ec6530`.
* **[recall]**: general knowledge, not re-checked against a primary
  source.

---

## 1. What the HRS is (public information, December 2026)

| Item | What is known | |
|---|---|---|
| Partners | NSF, NSF NRAO and USNO, announced 2026-07-16. Jointly funded; extends the USNO / NRAO partnership that runs the VLBA | [pub] |
| Purpose | High-resolution VLBI imaging; maintaining the ICRF and measuring Earth orientation (USNO's interest) | [pub] |
| Antennas | About 10 × 18 m, a variant of the ngVLA Main Array antenna (offset Gregorian, 7° lowest elevation), "operating in a phased or interferometric mode" | [pub] RFI |
| Sites | Preliminary: Alaska, Hawaii, Puerto Rico, West Virginia, Connecticut, Florida. Some at existing VLBA sites | [pub] |
| Frequency | 1.2 to 116 GHz (ngVLA bands) | [pub] |
| Schedule | All 10 antennas delivered within five years from FY2027. Construction and early operations "before the end of the decade" | [pub] |
| Relation to ngVLA | Works standalone, later becomes part of the 263-antenna ngVLA | [pub] |
| Community | ngVLA High-resolution Frontier Workshop, 22 to 24 March 2027: pulsars, transients, precision astrometry and geodesy; requirements on cadence, sub-arraying and data products. Program out in early to mid February 2027 | [pub] |

**What early data will look like.** No HRS antenna will produce data
before the demo. The nearest real hardware is the USNO long-baseline
prototype antenna. ngVLA Antenna Memo #15 gives its validation plan:

* **VLBA intensives:** it joins the VLBA UT1-UTC test observations.
* **S/X mode:** 16 × 32 MHz subbands (512 MHz), RHCP only, 2-bit VDIF,
  at about 2.2–2.4 and 8.4–8.9 GHz.
* **X/Ka mode:** possible, if USNO funds it.
* **Ku and K:** Ku-band satellite beacons and 22.2 GHz water masers for
  beam mapping and holography, ideally in dual polarization.
* **Correlation:** recorded on a Mark6 and correlated with DiFX (VLBA or
  USNO). The data path is therefore FITS-IDI → `importfitsidi` → MSv2.

[pub]

The ngVLA prototype antenna has also observed with the VLA as a "28th
antenna", on Perseus A. That data is internal to NRAO. [pub]

**USNO's routine VLBA use is short and sparse:**
* Daily one-hour intensives on Mauna Kea – Pie Town at S/X.
* Fortnightly sessions with up to four VLBA antennas. [pub]

Geodetic schedules switch among many sources in short scans. [recall]

### 1.1 What this means for the data visplot will see

| Property | Expected | Compared with the test MS in use |
|---|---|---|
| Antennas / baselines | 2 to 10 (45 baselines at most); VLBA + HRS combinations later | TW Hya 43; TL016B 10 |
| Baseline length | Up to ~8,000 km; ~10⁹ λ at the high bands | TL016B similar |
| Polarization | Single hand (RR only in the S/X validation mode), or RR/LL/RL/LR | TL016B RR/LL; TW Hya XX/YY |
| Spectral windows | 16+ subbands, possibly two bands far apart in one MS (S and X together) | TL016B 4 × 128 channels, one band |
| Integration | ~1 to 2 s [recall] | TL016B 2 s |
| Scans and fields | Many short scans over many sources (geodetic and astrometric); intensives 1 h | TL016B 44 scans, 3 fields |
| Station participation | Antennas join and drop out across a session; data with residual delay and rate before fringe fitting | Seen in TL016B (§7 of the consolidation note) |
| Autocorrelations | Present; used for amplitude calibration | Handled: `autocorr=` switch |

---

## 2. HRS use cases against visplot today

Status is for `2ec6530` (issue #55 UI). "Done" means implemented and
tested in the H-series. It does not mean validated by an HRS user.

| HRS use case | visplot | Status | Remaining |
|---|---|---|---|
| Faster, more reliable than plotms | Two-level rendering, frame cache, remote kernels | Done, not benchmarked | Benchmark on a VLBA-shaped MS (decided: deferred) |
| Waterfall (SPFLG-like), one baseline | `waterfall`, `phase-waterfall` presets, Baseline ◀ ▶ | Done (H3) | — |
| All-baseline waterfall (FTFLG-like) | `waterfall-all`, `baseline_combine` mean / median / max / coherent | Done (H4) | — |
| Baseline × time (TVFLG-like) | `vplot` raster, ordered by number or length | Done (H3) | — |
| Phase rms vs time / frequency / baseline length | `phaserms-time`, `-freq`, `-uvdist`; Coherence; AMP V DIFF, PHASE DIFF | Done (H2) | Default windows were set on ALMA data; check on VLBA data |
| Fringe check: phase slope across the band, per baseline | `spectrum` preset (scan-averaged amplitude over phase), Baseline ◀ ▶ | Done (H6); sloped tracks seen on TL016B | — |
| Rate / phase winding vs time | `timeseries` preset | Done (H6) | — |
| Bad-antenna survey | `antmatrix` (LISTR MATX), `zscore` | Done (H7) | — |
| Flag scopes (baseline / antenna / all; channel; IF; scan; field; Stokes) | "Flag reaches" | Done (H5) | — |
| Circular polarization | RR/LL handled; `raster_corr="parallel"` | Done (H8 B1) | Single-hand MS (RR only) not yet tested |
| Autocorrelation spectra (bandpass, RFI per station) | `autocorr="only"` with `spectrum` | Done (H6, H8) | — |
| Two bands in one MS (S + X) | Frequency gaps closed between SPWs (`freq_gaps=`, issue #36) | Done | Test a 2 GHz + 8 GHz MS: tick labels, gap closing, `spectrum` across both |
| Many fields, short scans | Field / Scan selection, scan stepping skips empty scans (#37) | Done | Test with dozens to hundreds of fields: list sizes, selector speed |
| Sparse time (intensives, fringe finders) | Real time with gaps; `time_gaps=` closes them | Done (#36) | — |
| uv coverage | Scatter X = U, Y = V (metres) can be set by hand | **Partial** | §3 |
| Closure phase (difmap `cpplot`) | Planned as `Axis.CLOSURE_PHASE`, Phase 4 | Absent | VLBI users trained on difmap will ask for it; not in CASR-385 |
| Calibration tables (delay, rate, Tsys: SNPLT) | Axis names reserved, no reader | Absent | Out of CASR-385; likely the next request after fringe fitting |
| Hardcopy with iteration | `plotfile=` done; `hardcopy=` with baseline iteration not done | Partial (B3) | Commissioning reports need per-baseline pages |

The requirement as written (CASR-385) is covered. The likely follow-up
requests, in order:
1. uv coverage (cheap; §3).
2. Hardcopy per baseline (B3).
3. Calibration tables.
4. Closure phase.

---

## 3. uv coverage

### 3.1 How AIPS, CASA and others do it today

| Package | How | Notes |
|---|---|---|
| **AIPS** | `UVPLT` with `BPARM = 6, 7` (u and v on the x and y axes) | Kilowavelengths. Usual data selection: sources, antennas, `BCHAN`/`ECHAN`, IFs, `UVRANGE`. Plotting all IFs or channels spreads each track radially. A common teaching exercise ("show the (u,v) coverage for all 32 IFs"). Whether UVPLT also draws (−u, −v) is **[recall]**: check before copying the behaviour |
| **CASA** | `plotms(xaxis='u', yaxis='v')` in metres, or `xaxis='uwave', yaxis='vwave'` in wavelengths | **[recall]** plotms plots only the stored (u, v), not the conjugate; users colour by antenna or SPW with `coloraxis`. The old `plotuv` task drew kλ coverage one field at a time, cycling colours by wavelength; it is not in CASA 6 [recall] |
| **difmap** | `uvplot` | Unflagged visibilities only; one point per baseline per IF, channels averaged within an IF; units Mλ (`mapunits`). Interactive: highlight one station, zoom, `S` for the nearest visibility's baseline, IF and time. First commands on the standard VLBI cheat sheet (`tplot`, `uvplot`, then `radplot`) |
| **Miriad** | `uvplt axis=uc,vc` | `uc`/`vc` plot both (u, v) and (−u, −v) in kλ. Older `uvcover` is deprecated in its favour |

**What users expect, in common:**
* **Units.** Wavelengths (kλ for connected arrays; Mλ, or ×10⁶ λ,
  for VLBI).
* **Hermitian points.** The (−u, −v) points are drawn, or can be
  switched on.
* **Aspect.** Equal scales on both axes.
* **Colour.** By baseline, antenna or IF.
* **Frequency.** Per-channel or per-IF positions, so bandwidth
  synthesis shows as radial spread.
* **Selection.** By field, since each source has its own coverage.

**Which flags count.** difmap and Miriad (default) show unflagged data
only. plotms shows both unless told otherwise. This is a real design
choice: see §3.3.

### 3.2 What visplot has

> **Update (uvcoverage slice 1, `devel/notes/drs/visplot/uvcoverage_slice1.md`):**
> U / V in wavelengths, U / V as Y on MSv4, flagged uv points hidden on
> every path, per-window averaging and the `uvcoverage` preset are in.
> Two statements below were wrong when written: flagged U / V were already
> hidden on the cached-frame path that serves nearly every scatter (only
> the uncached path left them unmasked), and U / V as Y did not work on
> MSv4 at all.
>
> **Update (slice 2, `uvcoverage_slice2.md`):** mirror points on by default
> (AstroVIPER's gridder uses both cells; a switch hides them), equal scales
> on Plot, and a window-level read so a whole session fits.
>
> **Update (slice 3, `uvcoverage_slice3.md`):** the window-level read also
> covers time averaging (by interval or scan), and hovering reads U, V in
> the axis unit.  Checked on `tl016b_sub.ms` and `tl018b.ms`: the uv plot
> redraws in about 1 s; the slow part on `tl018b.ms` is the default view's
> amplitude vs uv distance scatter (423 M samples), so the default view is
> an open question for the team.  The §3.3 table
> below is the proposal as written; where they differ, the notes win.

* `_SCATTER_X_OPTIONS` and `_SCATTER_Y_OPTIONS` both include `U` and `V`,
  so a V-vs-U scatter can be built by hand in the GUI. [code]
* `Axis.U` and `Axis.V` are in **metres** only. There is
  `UVDIST_LAMBDA` but no U or V in wavelengths. [code] `axes.py`
* As a Y axis, U/V are deliberately **not flag-masked**: "a UV-coverage
  plot should show every baseline sample that was actually observed".
  [code] `msv2_backend._lazy_quantity`
* **No conjugate points in the plotter.** Both backends have
  `query_uv_coverage(selection, include_conjugate=True)`, which returns
  (u, v) and (−u, −v) from UVW alone, without reading visibilities. The
  plotter does not call it; only `tests/manual/visplot/test_msv2_backend.py`
  does. [code]
* Categorical colouring by antenna, baseline, field, scan or SPW exists.
  [code] `colorize`
* No equal-aspect setting was found in the plotter or scatter code. [code]
* There is no preset, and the View drawer has no group for it.

### 3.3 Proposal: a `uvcoverage` view

A scatter preset, one panel, under the View drawer's "Survey" group (or
a new "Array and sampling" group):

| Aspect | Proposal |
|---|---|
| Axes | X = U, Y = V |
| Units | New `Axis.U_LAMBDA` / `Axis.V_LAMBDA` (DERIVED, like `UVDIST_LAMBDA`): per channel, so a multi-SPW selection spreads radially. Tick labels in kλ or Mλ by magnitude (`tick_format`); metres stay available |
| Conjugate | On by default, with a switch. Draw (−u, −v) as a second, identical layer, or double the frame, reusing `query_uv_coverage`'s logic |
| Aspect | Equal scale on X and Y, centred on the origin, symmetric limits (Bokeh `match_aspect=True` on the figure, or equal ranges set from max \|u\|, \|v\|) |
| Colour | Default: categorical by baseline. Antenna, SPW and scan are already available. By SPW shows the S/X split at once |
| Flags | **Hide flagged samples by default**, as every other visplot view does (and as difmap and Miriad do). The existing "Show flagged data" switch in the Flagging panel draws the flagged samples in the flagged colour on top, which shows what flagging removed, more clearly than plotms's mix of both. With channels averaged within an SPW, a point is drawn if any unflagged sample contributes to it. This changes the current U/V rule (deliberately unmasked, see §3.2) for every plot with U or V on an axis, not only this preset: one flag rule across the application. To check before building: whether "Show flagged data" applies to scatter panels as well as rasters |
| Averaging | Channels averaged within an SPW by default (difmap's one point per IF); "every channel" as an option. Time unaveraged. Point counts: 45 baselines × 2 s over 1 h ≈ 81k per SPW, ×2 with conjugates, well within the scatter guard |
| Selection | Per field (Field ◀ ▶ already steps). Antenna ticks highlight that antenna's tracks, like difmap's `uvplot "station"` |
| Flagging | Allowed today because U and V are native axes. A box in the uv plane flags those samples, which is a legitimate way to remove a baseline track. Keep it, but state in the box's message that it flags visibilities, not "coverage" |
| Readout | Baseline, time, SPW, field of the nearest point (difmap's `S`) |
| Hardcopy | `plotfile=` works unchanged; per-field pages come with B3 |

**Sizing.**

| Piece | Size |
|---|---|
| Preset with existing axes, conjugate layer, equal aspect | S |
| `U_LAMBDA` / `V_LAMBDA` with per-channel broadcast in both backends, with parity tests | M |
| kλ / Mλ tick labels | S |
| Total | About M |

**Tests.**
* Conjugate symmetry (a test already exists at the backend level).
* λ values equal metres × ν / c for a synthetic MS.
* Parity of MSv2 against MSv4.
* Rendered check on `tl016b_sub.ms`: 10 stations show the
  characteristic VLBA elliptical tracks.

**Related, smaller additions** (use the same pieces once the λ axes
exist):
* **difmap `projplot`.** Amplitude or phase against the uv distance
  projected on a position angle. A derived X axis.
* **`radplot` in Mλ.** radplot exists; check its UV-distance ticks at
  10⁸ to 10⁹ λ.

---

## 4. Test data

| Data set | Why | Where | State |
|---|---|---|---|
| `tl016b_sub.ms` / `tl016b_small.ms` | 10 VLBA stations, RR/LL, 4 SPWs, uncalibrated, autocorrelations | Darrell; split from CASA Guide TL016B | **In use** (`VLBA=` in `runtests.sh`) |
| `VLBA_TL016B_split.ms` | Same project, the xradio team's cut. Already passes their MSv2→MSv4 conversion, so it gives the MSv4 path real VLBI data | xradio stakeholder test sets (listed in the xradio MS v4 overview; fetched with the toolviper download helper) | To try |
| `global_vlbi_gg084b_reduced.ms` | VLBA + EVN: mixed antenna sizes, longest baselines, more stations than HRS | xradio stakeholder test set | To try |
| `ngEHT_E17A10.0.bin0000.source0000_split.ms` | Simulated next-generation VLBI array | xradio stakeholder test set | Optional |
| TL016B full FITS-IDI | The whole `importfitsidi` → `fringefit` flow; J1203+6031 is an ICRF3 source (astrometric flavour); before and after fringe fitting on the same data | CASA Guide "VLBA Basic Phase-referencing" | To build |
| TL016G | W3OH methanol masers (2.5 GB): spectral-line VLBI, narrow features in a waterfall; masers are in the prototype antenna's verification plan | CASA Guide "VLBA Basic Spectral Line" | Optional |
| EVN N14C3 | The standard CASA fringe-fitting tutorial; many stations, ANTAB | JIVE tutorial, EVN archive | Optional |
| Simulated HRS | `simobserve` with `ngvla-revD.lba.cfg` trimmed to one antenna at each of the 6 preliminary sites (or 10 VLBA-like sites); 16 SPWs across S and X; RR only; then delays and rates injected with the `sm` tool | Build | **Recommended**: the only way to get the single-hand, two-band, 16-SPW shape before real data |
| Prototype + VLA ("28th antenna") | Real ngVLA-antenna data | Internal (ngVLA commissioning team) | Ask |
| Prototype + VLBA, or a USNO VLBA intensive | Closest to HRS's first observations | Internal / USNO | Ask |

Caveat on simulation: plain `simobserve` gives perfect phases. Its value
is the *shape* (SPWs, hands, station count, uv tracks). Use real data to
judge the phase statistics' default windows.

---

## 5. Suggested demo script (about 15 minutes, on TL016B)

1. Open the MS; point out the plot summary and the reproducing
   `visplot(...)` call.
2. `uvcoverage` (if built) for the target field: the array at a glance.
3. `antmatrix`, then `vplot`: which station is bad.
4. `spectrum` on a fringe-finder scan, Baseline ◀ ▶: residual delays as
   phase slopes; the same after `fringefit` if a calibrated copy exists.
5. `phase-waterfall` and `phaserms-time`: phase stability per baseline.
6. `waterfall-all` with `max`: interference shared by baselines.
7. Flag with Flag reaches → antenna, for a time range; preview, undo,
   commit with backup.
8. `plotfile=` export of the same view.

---

## 6. Questions for the HRS team (the demo is the chance to ask)

1. Will commissioning data reach them fringe-fitted, or raw from DiFX?
   This decides the defaults for slope removal and phase-rms windows.
2. Which plotms or AIPS plots do they make today, in order? This is the
   best single input for the View drawer.
3. Single-hand (RCP) data in early tests: confirm.
4. Closure phase and calibration-table plots: needed for commissioning,
   or later?
5. Data sizes they expect per session (SPWs × channels × integration),
   for the frame-cache and scatter-guard limits.
6. Can we have one prototype test data set (VLA "28th antenna" or VLBA)
   before the demo?

---

## 7. Sources

* NRAO eNews 19.11 (HRS announcement; High-resolution Frontier Workshop):
  https://science.nrao.edu/enews/19.11/
* NRAO press release, 2026-07-16, "…Partner on Pathfinder for Next
  Generation Very Large Array": https://public.nrao.edu/news/ngvla-pathfinder/
* NRAO RFI, High Resolution Subarray antennas:
  https://info.nrao.edu/oas/cap/open-rfps/copy2_of_RequestforInformationHighResolutionSubarrayantennas.pdf
* ngVLA Antenna Memo #15, Long Baseline Antenna Prototype electronics
  concept: https://library.nrao.edu/public/memos/ngvla/NGVLAA_15.pdf
* ngVLA High-resolution Frontier Workshop:
  https://science.nrao.edu/science/meetings/2027/ngvla-high-resolution-frontier/
* ngVLA prototype first light (2026-05-18):
  https://aui.edu/nsf-nrao-leads-future-of-u-s-radio-astronomy-with-first-light-from-next-generation-very-large-array-prototype/
* VLBA UT1-UTC Intensives (Geiger et al., IVS 2018 GM):
  https://ui.adsabs.harvard.edu/abs/2019ivs..conf..219G/abstract
* xradio MS v4 overview (stakeholder test data sets):
  https://xradio.readthedocs.io/en/stable/measurement_set/overview.html
* ngVLA configuration files: https://ngvla.nrao.edu/page/tools
* CASA Guides: VLBA Basic Phase-referencing; VLBA Basic Spectral Line
  (https://casaguides.nrao.edu/)
* AIPS CookBook §6.3 (UVPLT): https://www.aips.nrao.edu/CookHTML/CookBookse35.html
* difmap `uvplot` help:
  https://ftp.eso.org/scisoft/scisoft4/sources/difmap/uvf_difmap/help/uvplot.hlp
* Miriad `uvplt`: https://www.atnf.csiro.au/computing/software/miriad/doc/uvplt.html
