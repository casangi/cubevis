# CASA calibration tables: issues, open questions, and example data wanted

*cubevis `calplot`, 2026-12-17. For George Moellenbrock (CASA calibration),
Des Small (xradio calibration schema, AstroVIPER), and the RADPS people
who would use the same data. A companion to
[`casa_caltab_xarray.md`](casa_caltab_xarray.md) (2026-11-16), which has
the background and the reader's design.*

This collects, in one place, what we have run into while building a
calibration-table reader (`cubevis.xarray.caltab`) and plotter (`calplot`)
for CASA tables and xradio calibration sets: each item with the date we
found it, what it is, what we do about it for now, and what we would like
to know. The last part lists the kinds of table we have not been able to
test, and where we have found (or think we can make) examples.

Section 0 is the short list: the few answers that would change what we
build. For everything else the code takes a stated default, and changing
it later is cheap.

**Dates** are when we found the item. **Status**: *open* (a question
waiting), *answered* (with whose answer and when), *ours* (a note on what
we did; nothing needed from you).

---

## 0. The short list

If you read only one section, please read this one. These are the items
where an answer would change what we build, or where we are guessing
and a wrong guess would give wrong plots. Each has a default we are
working with until we hear otherwise; the rest of the document is detail
and reference. We will keep this list current, and short.

| # | What we need | Why it matters | Until then we assume | Detail |
|---|---|---|---|---|
| K1 | **How a calibration set is arranged, and where its flags live** (including how "no solution" is told from "flagged") | It sets the shape of everything the reader builds and the flag commit writes back. Cheap to change now, expensive after calplot's flagging (our next stage) is built on it | A node per spectral window; a `FLAG` beside each dataset's parameters; a missing solution is NaN, flagged, and marked by `SOURCE_ROW` -1 | S1, S2, T8; Q6 |
| K2 | **How a fringe table will say its delays are in seconds** (CAS-14723), and from which CASA version | A reader that guesses wrong shows delays 10⁹ off, silently. Nothing in a table tells old from new | ns, as every table so far; `delay_unit="s"` by hand; a warning when delays look 10⁹ too small | T14; Q9 |
| K3 | **What the receptors are** when a table does not say (`PolBasis` is `unknown` in every table we have), and whether a calibration set may leave `polarization_type` out | Every plot's legend, and selecting by R/L or X/Y, depend on it; so does whether a set made from a CASA table is valid in the schema | Positional `pol_0`, `pol_1`; R/L or X/Y only when the caller says; `polarization_type` left out | T1, S5; Q1, Q12 |
| K4 | **Whether `PARAMERR` is an error or a fill value**, and how to tell | Several tables carry one value for every solution (1, 1 ns, 0.1 K, 0); drawn, they hide the data. The schema has to decide whether to carry it | Error bars only where the errors vary | T4; Q3 |
| K5 | **Whether gains carry a `parameter` axis** (and what a scalar gain's receptor is called) | Changes the shape of every G, B, T and Accor dataset the reader produces | No `parameter` axis on gains; a scalar gain's receptor is `all` | S3, S4; Q11 |
| K6 | **What AstroVIPER's (or RADPS's) calibration apply will look like** | We are about to define the interface visplot's "corrected on the fly" uses, with CASA behind it first; we would like AstroVIPER to fit it without a redesign | A Jones-level engine interface, per data selection; CASA's `applycal` / `mstransform` into a scratch MS as the first engine | A1; Q14 |
| K7 | **Small example tables of the types we have not seen** (section 3.2), especially ALMA Tsys with channels and basebands, BPOLY, polarization, and a changing reference antenna | Untested types are where the reader will be wrong. CASA's own test data (`casatestdata`) probably has most of them in small tables, and we cannot reach it | We test on TL016B and simulated tables only | Section 3 |

Not on the short list, though still open: the gain curve's polynomial
variable (Q5, needed only when we evaluate gain curves), the baseband in
cal tables (Q10, needed for plotbandpass, and the MS has it),
`TOTAL_BANDWIDTH` (Q7), whether flags are always per receptor (Q2), and
the naming and units questions (Q8, Q13).

---

## 1. Issues

### 1.1 What CASA's tables hold

| # | Found | Issue | What calplot does now | Status |
|---|---|---|---|---|
| T1 | 2026-11-15 | **`PolBasis` is `unknown` in every table** we have (14 tables, CASA 6.7.6 and 6.7.7, simulated and real). A cal table has no FEED or POLARIZATION subtable, so nothing in it says whether its receptors are R/L or X/Y. | Receptors are positional (`pol_0`, `pol_1`). The caller may say what they are (`polarization_type=["R", "L"]`); otherwise the plots say `pol_0`/`pol_1`. | **open** (Q1, Q12) |
| T2 | 2026-11-15 | **A fringe table has 8 values per row**: phase, delay, rate and dispersive delay for each of two receptors. The dispersive delay is 0 throughout, with SNR 0. | Read as four arrays. | answered in part (George, 2026-11-18: units, see T13) |
| T3 | 2026-11-15 | **`FLAG` and `SNR` are per parameter but vary only per receptor.** Within a receptor CASA writes one SNR for each solved parameter (0 for the unsolved dispersive delay) and flags the parameters together. True of every table we have. | One flag and one SNR per receptor; the reader warns if a table ever differs. | **open** (Q2) |
| T4 | 2026-11-15, widened 2026-12-17 | **`PARAMERR` holds one value for every solution.** First seen in the fringe tables (1.0). On 2026-12-17 we found the same in every TL016B table that has a `PARAMERR`: 1.0 for a fringe fit's phase, rate and dispersive delay; 1 ns for its delay; 0.1 K for Tsys; 0 for the K table. Drawn as error bars, the ±1 ns placeholder hides the fringe delays (about ±0.5 ns) completely. | Error bars are drawn only when the errors vary. | **open** (Q3) |
| T5 | 2026-11-15 | **`ANTENNA2` is the reference antenna** for G, T, B and Fringe, and -1 for K, Accor, Tsys and the gain curve. The reference antenna is constant in every table we have. | Kept per solution; shown in the readout when it is not the antenna itself. | **open** (Q4): no table with a changing reference |
| T6 | 2026-11-15 | **The gain curve (`EPowerCurve`) has `FIELD_ID` and `SCAN_NUMBER` -1**, 16 values per row, and on TL016B only the first is non-zero. | Read as a type the schema does not know: 16 numbers along `parameter`. | answered in part (George, 2026-11-18: two receptors × eight polynomial coefficients, CAS-8548; plot the evaluated polynomial). **open** (Q5): the variable and order |
| T7 | 2026-11-15 | **Solution times differ by spectral window.** The TL016B fringe fit has 58 times in each of four windows, 217 different times in all. | One node per window in the tree. | answered (George, 2026-11-18: arrangement still under discussion) |
| T8 | 2026-11-15 | **Tsys is ragged.** Each antenna has its own times: 5,664 rows per window where 11,810 would fill a time × antenna grid. The real Tsys also has unflagged values up to about 13,800 K. | A missing solution is NaN, flagged, with `SOURCE_ROW` -1; the reader tells "missing" from "flagged" and marks such a table `ragged`. Plots break lines at gaps in time, not at missing rows. | answered (George, 2026-11-18: missing is nominally flagged; how to say *why* is not settled). **open** (Q6) |
| T9 | 2026-11-16 | **A one-channel table carries its band in `CHAN_WIDTH`**: for G, K and Fringe, `CHAN_FREQ` is the middle of the band solved over and `CHAN_WIDTH` its full width. `TOTAL_BANDWIDTH` holds the sum of the channel *frequencies*, not a width. | `CHAN_WIDTH` is used. | **open** (Q7) |
| T10 | 2026-11-16 | **A K delay's phase is referenced to the table's own `CHAN_FREQ`**: phase = 2π · delay · (frequency − `CHAN_FREQ`). Found by experiment against `applycal`. | `evaluate("phase")` uses it; matches `applycal` within 1e-4 rad. | answered (George, 2026-11-18: the table's frequency is authoritative) |
| T11 | 2026-11-16 | **`applycal` refuses a cal table whose subtables are not valid MS subtables** ("not a valid MSObservation"). | Tables we write use arcae's MS descriptors for their subtables. | ours |
| T12 | 2026-11-16 | **`WEIGHT` exists but has no cells.** | Ignored. | ours |
| T13 | 2026-11-18 | **The dispersive delay's units**: s⁻¹ (phase = 2π · D / ν). | The schema gives it `Hz` (2026-12-17). | answered (George, 2026-11-18). **open** (Q8): is `Hz` the right name in xradio's units |
| T14 | 2026-11-18 | **CAS-14723: fringe-fit tables will store the ordinary delay in s, not ns.** Nothing in a table says which it holds, so a reader that converts ns to s will make new tables' delays 10⁹ too small. | Takes ns (as every table so far); `CalTableReader.open(..., delay_unit="s")` reads a new table; with neither, a warning when delays come out below 1e-15 s (2026-12-17). A magnitude check is a fallback, not a fix. | **open** (Q9) |
| T15 | 2026-12-16 | **A cal table's `SPECTRAL_WINDOW` subtable has no `BBC_NO`**, so a table alone cannot group windows by baseband (plotbandpass's `basebands`, `overlay='baseband'`). | Planned: read it from the MS named in `MSName` when it is at hand. | **open** (Q10) |
| T16 | 2026-12-16 | **BPOLY tables**: not read yet. Their column layout (polynomial coefficients, the frequency range they are normalised to) has to be checked on a real table before coding. | Not read. | data wanted (section 3) |
| T17 | 2026-12-26 | **`flagdata` cannot select one receptor of a fringe table.** Selection by solution element is through `correlation='Sol1'`, `'Sol2'`, …; on TL016B's `tl016b.gff` (CASA 6.7), `'Sol1'`, `'Sol2'` and `'Sol1,Sol2'` with `mode='manual'` all flag nothing ("There is no agent to run in list"). Every run warns "The 4th … 7th correlation is unknown: 37 … 40": the elements past the fourth (pol_1's phase, delay, rate and dispersive delay, T2) have no correlation type. Without `correlation`, `flagdata` flags all eight elements of a row, both receptors. | calplot flags one receptor's four elements (with the reach "All receptors", all eight). Checked against `flagdata` and `applycal` on TL016B: with both receptors, calplot's `FLAG` column and the data flags `applycal` derives from it are identical to `flagdata`'s (2026-12-26). | **open** (Q16) |

### 1.2 The xradio calibration schema (PR 578, branch `545-calset-schema`)

As read on 2026-11-16 (code at `f871ae3`; discussion to George's text of
2026-11-09; PR 690's Conventions page).

| # | Found | Issue | What we do now | Status |
|---|---|---|---|---|
| S1 | 2026-11-16 | **How a calibration set is arranged as a tree** is not in the code or the discussion. Windows differ in times and channel counts in every real table (T7). | A node per spectral window. | answered (George, 2026-11-18: under discussion; may reach beyond SPW and scan) |
| S2 | 2026-11-16 | **Where flags live, and how a missing solution is marked**, is not settled. PR 690's `FlagArrayBase` asks (its question 7) whether it fits PR 578's flags. | A `FLAG` beside every dataset's parameters; missing = NaN + flagged + `SOURCE_ROW` -1. | answered in part (T8). **open** (Q6) |
| S3 | 2026-11-16 | **A `parameter` axis on phenomenological gains** (1 for a diagonal gain, 2 for a full Jones) is proposed in the discussion but not in the code. | G, B, T and Accor gains have no `parameter` axis. | **open** (Q11) |
| S4 | 2026-11-16 | **A scalar gain's one receptor** is "non-specific" in the discussion, with no label given. | Labelled `all` (ours). | **open** (Q11) |
| S5 | 2026-11-16 | **`polarization_type` cannot be filled from a CASA table** (T1). | Left out unless the caller gives it. | **open** (Q12) |
| S6 | 2026-11-16 | **The positional labels**: the thread writes `pos_0`, `pos_1`; xradio's MSv2 and ASDM converters write `pol_0`, `pol_1`. | `pol_0`, `pol_1`, as the converters. | **open** (Q13) |
| S7 | 2026-11-16 | **PR 578's module uses `UnitsRadians`, `UnitsSeconds` and `UnitsDimensionless` without importing them**; it will fail to import once PR 690 lands. | Nothing; noted for Des. | for Des |
| S8 | 2026-11-16 | **Every array has units** in the discussion; an unknown type's values have none. | No units on the generic form. | **open** (Q11) |
| S9 | 2026-11-16 | The trees we build have **not been run through xradio's schema checker**: PR 578's module does not import on a branch we can use (S7). | — | waiting for S7 |

### 1.3 Applying calibration, and the atmosphere

| # | Found | Issue | What we plan | Status |
|---|---|---|---|---|
| A1 | 2026-12-16 | **casatools cannot give calibrated (corrected) data for a selection in memory.** On-the-fly calibration in visplot, as plotms does it, needs `applycal` (or `mstransform` with a Cal Library) into a scratch MS. | An engine interface (like `cubevis/imaging`'s deconvolver harness) with a CASA harness first, and room for another engine. | **open** (Q14) |
| A2 | 2026-12-16 | **The atmosphere model** (plotms's `showatm` / `showtsky`, plotbandpass's atmosphere overlays) is CASA's ATM library (C++, under `casatools/src/code/atmosphere`), reached through the `atmosphere` tool. AstroVIPER's `find_continuum` takes the transmission and sky temperature as inputs; we found no other source of them in AstroVIPER or RADPS. | ATM as a small package of its own with a pybind11 interface (decided 2026-12-16, reluctantly: it keeps a C++ dependency). | **open** (Q15) |

---

## 2. Open questions

Grouped by who we think can answer. The numbers are referred to above.

**For CASA (George)**

- **Q1** (T1). Could CASA fill in `PolBasis` when it writes a table and the
  MS is at hand?
- **Q2** (T3). Is it guaranteed that a receptor's parameters are flagged
  together and share one SNR, or can they be flagged separately?
- **Q3** (T4). Which solvers fill `PARAMERR` with a real error, and which
  leave a fill value? Is there a way to tell from the table (a keyword, the
  type)? If not, could the fill be NaN, or the column left out?
- **Q4** (T5). With `gaincal(refantmode="flex")` and the like, is
  `ANTENNA2` the reference used for *that* solution, row by row?
- **Q5** (T6). For `EPowerCurve`: the polynomial's variable (elevation or
  zenith angle; degrees?), the order of the eight coefficients, and which
  receptor comes first. Why is only the first value non-zero on TL016B (a
  VLBA table)?
- **Q7** (T9). Is `TOTAL_BANDWIDTH` holding the sum of the frequencies a
  bug? A one-channel table's bandwidth would be useful there.
- **Q9** (T14). After CAS-14723, how will a table say that its delays are
  in seconds: a keyword, a table version, or only the CASA version that
  wrote it (and which version)? Will old tables be left as they are?
- **Q10** (T15). Could a cal table's `SPECTRAL_WINDOW` carry the baseband
  (`BBC_NO`), as the MS's does?
- **Q16** (T17). How is one receptor of a fringe table selected in
  `flagdata` (and `flagcmd`)? Is `Sol1` meant to work for an 8-element
  `FPARAM`, and which elements should it reach: the first receptor's four
  parameters, or the first parameter only? Is flagging one receptor's
  solution and not the other's something CASA supports on purpose for
  fringe tables (calplot can now do it, and `applycal` honours it)?

**For the schema (Des)**

- **Q6** (T8, S2). Missing versus flagged: our proposal is to keep both,
  as we do now (missing = flagged + a "no row" marker), or to give a flag
  a reason code. The ragged Tsys plots show the difference better than
  words; we can send them.
- **Q8** (T13). Is `Hz` the right unit name for the dispersive delay in
  xradio's units?
- **Q11** (S3, S4, S8). Will a diagonal gain always carry the `parameter`
  axis (length 1), or may it be left off? What is a scalar gain's receptor
  called? What units does a type the schema does not know get?
- **Q12** (S5). May `polarization_type` be left out of a set converted from
  a CASA table, or must the set point at an antenna dataset?
- **Q13** (S6). `pos_0`/`pos_1` or `pol_0`/`pol_1`?
- **The tree's arrangement** (S1) and **where flags live** (S2) are still
  the two things most worth settling before more is built on them. A node
  per window is cheap for us to change now.
- **Suggestion**: store the frequency a delay-like parameter is referenced
  to, and the band a one-channel solution stands for (T9, T10).

**For AstroVIPER and RADPS (Des, and whoever owns it)**

- **Q14** (A1). What will AstroVIPER's calibration apply look like
  (Jones-level, per selection, lazily)? Does RADPS plan one? We would like
  calplot and visplot's "corrected on the fly" to be able to use it
  instead of CASA.
- **Q15** (A2). Does RADPS or AstroVIPER plan an atmosphere model (ATM or
  another), or will transmission always come from outside?

---

## 3. Example data wanted

### 3.1 What we have tested on

- **TL016B** (VLBA, 4 windows, 10 antennas; CASA 6.7.7), made by
  `devel/tools/calplot/tl016b_caltables.py` from the CASA guide "VLBA Basic
  Phase-referencing Calibration and Imaging": Accor, B, EPowerCurve, Fringe
  (multi-band and single-band), Tsys; and `cal1.*` G (amplitude and phase)
  and K.
- **A simulated set** (`devel/tools/calplot/make_caltables.py`, needs
  casatools): G, T, B, K, Fringe, Tsys, Accor from a simulated MS. Not
  rebuilt since 2026-11-16.

### 3.2 What we have not seen

| Kind | Why it matters to calplot | Best lead (section 3.3) |
|---|---|---|
| ALMA Tsys **with channels**, per scan | plotbandpass's main use; Tsys against frequency; waterfall | L3, L5 |
| ALMA B with **TDM and FDM** windows, **four basebands**, with the MS | basebands (T15), `overlay='baseband'` | L3, L5 |
| **BPOLY** (and GSPLINE) | T16; plotbandpass reads BPOLY | L7 (make it) |
| **WVR** (`wvrgcal`) | a type we do not read yet | L3, L4, L5 |
| **Polarization**: D (`Df`, `Dflls`), X (`Xf`), cross-hand delay (`KCROSS`), XY phase | leakages against antenna/frequency; Miriad's and plotms's views | L3, L6 |
| **antpos, opacity, requantizer, switched power, VLA gain curve** (`gencal`) | small types; VLA's prior calibrations | L4, L6 |
| A **changing reference antenna** (real) | T5, Q4; re-referencing | L7 (make it) |
| A fringe table with the **dispersive delay solved** | T2, T13 | L7 (needs CASA's option) |
| A fringe table **after CAS-14723** (delays in s) | T14 | CASA (a development build) |
| The **MS** the TL016B tables were solved from | T1 (receptors from the MS), T15, and the cal-table overlay in visplot | L1 |
| A **pre-3.4 format** table (`CAL_DESC`) | to refuse it with a clear message | L3 (TW Hya SV tables are of that era) |
| Single-dish (`sdcal`: sky, Tsys) | types we have not looked at | L1 (an ALMA single-dish MS to run `sdcal` on) |

### 3.3 Where to find them

What we checked on 2026-12-17 (sizes from the servers' listings). We could
not download any of them from where we work; they are for Darrell, or
whoever has CASA and a fast link.

- **L1. casangi's test data** (`toolviper.utils.data.download`; manifest
  version v0.0.31, at `https://downloadnrao.org/file.download.json`).
  Small, and already used by xradio's tests:
  - `locit-input-pha.cal` — a **VLA phase cal table** (astrohack's
    antenna-position input), 92 KB. A VLA G table with many antennas and
    R/L feeds, which we have not seen.
  - `fft_locit_input.sbd` — an **ngVLA single-band fringe-fit table**,
    60 KB.
  - `VLBA_TL016B_split.ms` — 9.4 MB, a subset of the TL016B observation
    our tables come from. `devel/tools/calplot/tl016b_caltables.py` takes
    such a subset as its input, so it gives an MS to go with the tables
    (receptors, basebands, visplot overlays) and a base for L7.
  - `tmp_asdm` (ALMA ASDM, 3.4 MB): may hold `CalWVR` / `CalAtmosphere`
    for the atmosphere inputs (A2).
  - ALMA single-dish MSs (`uid___A002_..._small.ms`, 6–16 MB) for `sdcal`.

  ```python
  from toolviper.utils.data import download
  download(["locit-input-pha.cal", "fft_locit_input.sbd", "VLBA_TL016B_split.ms"], folder="caltables")
  ```

- **L2. CASA's own test data** (`casatestdata`, fetched by
  `casatestutils.sparse_check`). The task tests of `plotbandpass`,
  `plotms`, `polcal`, `gencal`, `fringefit`, `bandpass` (BPOLY) and
  `sdcal` should have small tables of most kinds above. We could not
  reach it (NRAO's open Bitbucket answers 404 to us); someone inside NRAO
  can list it. **The quickest route to most of section 3.2.**

- **L3. ALMA Science Verification, 3C286 Band 6 polarization**
  (`https://almascience.nrao.edu/almadata/sciver/3C286Band6/`):
  `3C286_Band6_UncalibratedData.tgz`, 6.2 GB, three ASDMs; CASA guide
  "3C286_Band6Pol_Calibration_for_CASA_5.1". Running the guide's
  calibration gives an ALMA set in one go: Tsys with channels, WVR, B, G,
  and the polarization tables, with the MS and its ASDM subtables
  (basebands, weather, `CalWVR`). The most complete single source.
  The other SV directories hold *uncalibrated MS and tables* tarballs too:
  `AntennaeBand7/Antennae_Band7_UnCalibratedMSandTablesForReduction.tgz`
  (16 GB, 2012: Tsys, WVR and antenna positions supplied with the data)
  and `TWHya/TWHYA_BAND7_UnCalibratedMSAndTablesForReduction.tgz` (4.0 GB,
  2011: tables from before CASA 3.4, so the old format).

- **L4. VLA pipeline products** (`https://data.nrao.edu`): for any
  pipeline-calibrated scheduling block, the calibration tarball
  (`*.caltables.tgz`) holds the prior calibrations (gain curve, opacity,
  requantizer, switched power, antenna positions) and the delay, bandpass
  and gain tables. A public SB from a recent workshop (for example
  `TDRW0001`, used at the 2022 VLA data reduction workshop) would do; the
  tables are small even when the data are not.

- **L5. ALMA pipeline products** (the ALMA archive, through
  `https://data.nrao.edu` or the ALMA Science Archive): a public, pipeline
  calibrated execution block's calibration products hold the pipeline's
  Tsys, WVR, antenna-position, bandpass, phase and amplitude tables
  **[recall: not re-checked]**. With L3, enough for plotbandpass.

- **L6. VLA polarization**: the 3C75 and 3C391 CASA guides
  (`http://casa.nrao.edu/Data/EVLA/3C391/3c391_ctm_mosaic_10s_spw0.ms.tgz`,
  3.1 GB) produce `KCROSS`, `Df` and `Xf` tables when run, and VLA prior
  calibrations through `gencal`.

- **L7. Make them ourselves** from an MS we have (`VLBA_TL016B_split.ms`
  through `tl016b_caltables.py`, or the simulated MS), with casatasks: `gaincal(refantmode="flex")` for a
  changing reference; `bandpass(bandtype="BPOLY")`; `gaincal(gaintype=
  "GSPLINE")`; `gaincal(gaintype="T")`; `fringefit` with the dispersive
  delay among its solved parameters, if 6.7 allows it. `make_caltables.py`
  is the place for these, with known answers, as for the rest of the
  simulated set.

- **L8. EVN VLBI tutorials** (Des's N14C3 tutorial,
  `https://www.jive.eu/~small/FringeFitting/n14c3_tutorial.html`; the
  ERIS 2024 tutorial's `n23c2-eris-vlbi.tar.gz`, 320 MB, which comes with
  Tsys and gain-curve tables): an EVN fringe fit and EVN Tsys and gain
  curves beside VLBA's.

### 3.4 Order we would take them in

1. **L1** (minutes): the VLA phase table, the ngVLA fringe table, and the
   TL016B MS.
2. **L2**, if someone can list it: likely most of section 3.2 in small
   tables.
3. **L7**: BPOLY, GSPLINE, T, a changing reference antenna, with known
   answers.
4. **L3**: the ALMA set (Tsys with channels, basebands, WVR,
   polarization), for the plotbandpass replacement.
5. **L4**: VLA prior calibrations.

---

## 4. Changes on our side since 2026-11-16

So that the earlier document and this one agree:

- Delays are in seconds in the tree; calplot shows ns. Fringe tables take
  `delay_unit=` (T14).
- The dispersive delay has units `Hz` (T13).
- `CalTableReader` gives each solution's reference antenna and its place
  on the window's time axis; says which antennas miss solutions; and marks
  a ragged table (T5, T8).
- Error bars only where the errors vary (T4).
- `DataTree.ds` is deprecated in xarray 2026.12; the example now uses
  `.dataset`.
- calplot writes flags (2026-12-22 to 26): box or click on solutions,
  with reaches (all receptors, windows, antennas at those times,
  channels), written to `FLAG` with a backup and read back. One receptor
  is flagged as all its parameters together (T3); on a fringe table that
  is four of the row's eight elements (T17).
