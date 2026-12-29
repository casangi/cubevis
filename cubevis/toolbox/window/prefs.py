"""User preferences for visplot (and, in its own group, interactive clean):
how the tool looks and behaves, never what data it shows or how they are
computed.

Design: ``devel/notes/drs/review/notebook_state_design.md`` (section
"Preferences") and spin-off issue 6 of ``issue35_spinoffs.md``
(2026-11-25 .. 2026-11-27, with Darrell).

Three groups:

``app``
    The visplot application: theme, initial layout, toolbar, whether the
    sidebar starts open.
``grid``
    The Grid layout's own controls: rows and columns per page, color
    scope, axes common or per cell, playback speed and looping.  A group
    of its own because a grid could be shown on its own too (a notebook
    cell of every baseline); its keys are short (``rows``), the arguments
    they supply keep their names (``gridrows``).
``panel``
    Defaults for every plot panel (Panels A and B, and a panel shown on
    its own once that exists): time labels, gaps, colormaps, flag display,
    (gear_pin, read but unused since issue #50).  Raster-only and
    scatter-only settings are named by kind (``raster_cmap``), not kept
    in groups of their own: a panel can switch kind, and most settings
    mean the same for both.

``calplot``
    The calibration table plotter (2026-12-18): its theme, and the file
    name pattern its Save PNG… starts with (C1e2).  Its grid uses the
    ``grid`` group.
``iclean``
    Interactive clean (2026-12-06): the image colormap and whether the
    statistics are of the whole channel or of the masked region.  Not the
    control tab (it would move away from the iteration controls), nor
    anything the call sets.  Same file and layers; iclean reads this
    module (it is standard library only).

Layers, lowest first: built-in defaults < the user file
(:func:`user_prefs_path`, ``~/.config/cubevis/prefs.json``) < an override
file (``prefs=<path>`` or ``$CUBEVIS_PREFS``) < explicit arguments.  An
override is partial: only the keys it sets, so the user file still
supplies the rest.  ``prefs=False`` (or ``CUBEVIS_PREFS=none``) uses the
built-in defaults only -- for tests and reproducible runs.  A file is
never looked for anywhere else (no hidden functionality).

The file::

    {"format": "cubevis.visplot.prefs", "schema": 1,
     "app":   {"theme": "light", "layout": "over"},
     "grid":  {"rows": 4, "loop": false},
     "panel": {"time_labels": "elapsed"}}

A value that is not valid, an unknown key, or a file that cannot be read
is reported (:attr:`Prefs.problems`, logged as a warning) and ignored: a
preference file must never stop visplot from starting.  An explicit
argument is validated by the plotter as before and does raise.

Saving ("Save my defaults…" in the sidebar, ``save_prefs()``)
writes only what differs from the layer below the file written
(:func:`baseline_for`; agreed 2026-11-30): later built-in defaults then
still reach whatever the user never chose, and an override stays partial.
The sidebar's button can save to another file; only the user file is read
without being named.

A value of ``None`` for a key means "not set here": the layer below
supplies it.  For ``raster_cmap`` / ``scatter_cmap`` the built-in default
is ``None``: the colormap follows the theme (see ``_raster_cmap_user_set``
in ``visibility_plotter.py``); a saved colormap is a choice the user made
and is kept across theme changes, as an explicit argument is.

Standard library only (palette names are checked with a lazy import), so
the rules here are tested without Bokeh or an MS.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Union

log = logging.getLogger(__name__)

FORMAT = "cubevis.visplot.prefs"
SCHEMA = 1
ENV = "CUBEVIS_PREFS"
#: ``$CUBEVIS_PREFS`` / ``prefs=`` value that means "built-in defaults only"
NONE_VALUES = ("none", "off", "false", "0")

GROUPS = ("app", "grid", "panel", "iclean", "calplot", "calibration")

# Vocabularies.  Copies of the plotter's own (which live in modules that
# import Bokeh / numpy); tests/manual/visplot/test_prefs.py pins each to
# its source.
THEMES = ("dark", "light")
LAYOUTS = ("one", "side", "over", "grid", "raster", "scatter")
GRID_COLOR_SCOPES = ("cell", "page", "grid")      # vis_grid_source.COLOR_SCOPES
GRID_MAX = (8, 8)                                 # gridplot.grid_view.MAX_POOL
GRID_SCALES = ("common", "per cell")              # gridplot.grid_view.SCALES
GRID_SPEEDS = (0.5, 1, 2, 4, 8)                   # gridplot.grid_view.SPEEDS
TIME_LABELS = ("utc", "elapsed")
GAPS = ("shown", "closed")                        # raster_grid.normalize_time_gaps
FLAG_DISPLAY_MODES = ("hide", "color")            # flag_controls.DISPLAY_MODES
ICLEAN_STATISTICS = ("channel", "mask")           # CubeMask: Channel / Mask Statistics

#: the fields a calplot PNG pattern may use (calplot.export.FIELDS)
#: calplot's flag reaches (calplot.flags.REACHES; not imported, so this
#: module needs nothing of calplot)
CAL_REACHES = ("receptors", "spws", "antennas", "channels")
PNG_FIELDS = ("page", "antenna", "spw", "value", "table", "view")

_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_NAME = re.compile(r"^[a-zA-Z]+$")


class PrefError(ValueError):
    """A preference value that is not valid (the message says why)."""


# ---- validators: return the value to use, or raise PrefError ---------- #

def _choice(options):
    def check(v):
        if isinstance(v, str) and v in options:
            return v
        raise PrefError(f"must be one of {', '.join(options)}")
    return check


def _bool(v):
    if isinstance(v, bool):
        return v
    raise PrefError("must be true or false")


def _grid(i):
    def check(v):
        if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= GRID_MAX[i]:
            return v
        raise PrefError(f"must be an integer 1..{GRID_MAX[i]}")
    return check


def _speed(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v in GRID_SPEEDS:
        return v
    raise PrefError(f"must be one of {', '.join(str(x) for x in GRID_SPEEDS)} (pages per second)")


def _color(v):
    # A hex color or a CSS color name (what Bokeh accepts as a color string)
    if isinstance(v, str) and (_HEX.match(v) or _NAME.match(v)):
        return v
    raise PrefError("must be a color: #rrggbb, #rgb or a CSS color name")


def _cmap(role):
    def check(v):
        if v is None:
            return None
        if not isinstance(v, str):
            raise PrefError("must be a colormap name or null")
        try:
            from ..gridplot import palettes
            names = palettes.raster_names() if role == "raster" else palettes.scatter_names()
        except Exception:                       # pragma: no cover - palettes is stdlib-only
            return v
        if v not in names:
            raise PrefError(f"must be one of {', '.join(names)} (or null: follow the theme)")
        return v
    return check


def _png_pattern(v):
    """A file-name pattern for calplot's PNGs: text, with only
    :data:`PNG_FIELDS` in braces."""
    import string
    if not isinstance(v, str) or not v.strip():
        raise PrefError("a file name pattern, such as '{table}-plots/{view}-page{page}.png'")
    try:
        names = {f for _l, f, _s, _c in string.Formatter().parse(v) if f is not None}
    except ValueError as exc:
        raise PrefError(f"{v!r}: {exc}") from None
    bad = sorted(n or "{}" for n in names if n not in PNG_FIELDS)
    if bad:
        raise PrefError(f"{v!r}: no field {', '.join(bad)} (it may use "
                        + ", ".join("{" + f + "}" for f in PNG_FIELDS) + ")")
    return v.strip()


def _reaches(v):
    """calplot's Flag reaches: a list of :data:`CAL_REACHES` names."""
    if isinstance(v, (list, tuple)) and all(isinstance(r, str) for r in v):
        bad = [r for r in v if r not in CAL_REACHES]
        if not bad:
            return [r for r in CAL_REACHES if r in v]
        raise PrefError(f"unknown {', '.join(bad)}; any of {', '.join(CAL_REACHES)}")
    raise PrefError(f"a list of any of {', '.join(CAL_REACHES)} (empty: what is drawn)")


def _scratch_gb(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= 1e6:
        return float(v)
    raise PrefError("a size in GB, more than 0")


def _folder_or_none(v):
    if v is None or (isinstance(v, str) and v.strip()):
        return None if v is None else v.strip()
    raise PrefError("a folder, or null (a new temporary folder)")


def _iclean_palette(v):
    """An image colormap by the name iclean's Colormap menu shows it, or
    None (the default, Plasma)."""
    if v is None:
        return None
    if not isinstance(v, str):
        raise PrefError("must be a colormap name or null")
    try:
        from cubevis.bokeh.state import available_palettes
        names = list(available_palettes())
    except Exception:                       # pragma: no cover - Bokeh is there with iclean
        return v
    if v not in names:
        raise PrefError(f"must be one of iclean's colormaps ({', '.join(names[:6])}, ...) "
                        "or null (the default)")
    return v


@dataclass(frozen=True)
class Pref:
    """One preference: its built-in default, its check, and the
    ``VisibilityPlotter`` argument it supplies (None: it exists only in the
    GUI, set as the GUI is built)."""
    default: Any
    check: Callable[[Any], Any]
    doc: str = ""
    arg: Optional[str] = None


#: The known preferences.
PREFS: Dict[str, Dict[str, Pref]] = {
    "app": {
        "theme":           Pref("dark", _choice(THEMES), "dark or light chrome and palettes", "theme"),
        "layout":          Pref("side", _choice(LAYOUTS), "the layout at startup", "layout"),
        "pin_layout":      Pref(False, _bool, "presets keep the layout", "pin_layout"),
        "compact_toolbar": Pref(True, _bool, "the compact toolbar", "compact_toolbar"),
        # Issue #55 (2026-12-10): True opens the Data drawer, pinned, at
        # startup; the default is every drawer closed, the plots full width.
        "sidebar_open":    Pref(False, _bool, "the Data drawer is open (pinned) at startup"),
    },
    "grid": {
        "rows":  Pref(3, _grid(0), "rows per page", "gridrows"),
        "cols":  Pref(3, _grid(1), "columns per page", "gridcols"),
        "color": Pref("page", _choice(GRID_COLOR_SCOPES), "which cells share a color range", "gridcolor"),
        "scale": Pref("common", _choice(GRID_SCALES), "axes common to the cells or per cell"),
        "speed": Pref(1, _speed, "playback, pages per second"),
        "loop":  Pref(True, _bool, "playback starts again at the end"),
    },
    "panel": {
        "time_labels":        Pref("utc", _choice(TIME_LABELS), "time axes: UTC or elapsed", "time_labels"),
        "time_gaps":          Pref("shown", _choice(GAPS), "gaps on a Time axis", "time_gaps"),
        "freq_gaps":          Pref("shown", _choice(GAPS), "gaps on a frequency axis", "freq_gaps"),
        "raster_cmap":        Pref(None, _cmap("raster"), "raster colormap (null: follow the theme)", "raster_cmap"),
        "scatter_cmap":       Pref(None, _cmap("scatter"), "scatter colormap (null: follow the theme)", "scatter_cmap"),
        "flag_display":       Pref("hide", _choice(FLAG_DISPLAY_MODES), "pending flags: hidden or colored", "flag_display"),
        "flag_color":         Pref("#ff00ff", _color, "color of pending flags", "flag_color"),
        "flag_show_flagged":  Pref(False, _bool, "show data already flagged", "flag_show_flagged"),
        "flag_flagged_color": Pref("#7f849c", _color, "color of data already flagged", "flag_flagged_color"),
        "gear_pin":           Pref(False, _bool, "no effect since issue #50 (the gear columns "
                                    "have no Pin); read so older files still load"),
    },
    # interactive clean (2026-12-06): how its image is shown, never what is
    # cleaned -- the iteration and automask values come from the call
    "iclean": {
        "palette":    Pref(None, _iclean_palette, "the image colormap (null: the default, Plasma)"),
        "statistics": Pref("channel", _choice(ICLEAN_STATISTICS),
                           "statistics of the whole channel or of the masked region"),
    },
    # calplot (M0d, 2026-12-18): the calibration table plotter's own look.
    # Its grid shares the "grid" group's rows, columns and scale.  Here
    # first so that a file holding it is read without complaint by every
    # cubevis from now on; calplot reads it itself (no plotter argument).
    "calplot": {
        "theme": Pref("dark", _choice(THEMES), "dark or light chrome and palettes"),
        # C1e2 (2026-12-18): what Save PNG… and plotfile= start with
        "png":   Pref("{table}-plots/{view}-page{page}.png", _png_pattern,
                      "the file name pattern of Save PNG… (relative: from where Python runs)"),
        # A1a (2026-12-28): Flag reaches, saved by Save my defaults…
        "flag_reach": Pref([], _reaches, "what a flag takes besides the solutions drawn"),
    },
    # calibration on the fly (A1a, 2026-12-28): visplot's "corrected (on the
    # fly)" writes the calibrated selection to scratch data; these bound it.
    # Set in the file (no control changes them yet).
    "calibration": {
        "scratch_gb":  Pref(2.0, _scratch_gb,
                            "the largest scratch copy made without narrowing it to the view (GB)"),
        "scratch_dir": Pref(None, _folder_or_none,
                            "where scratch copies go (null: a new temporary folder; on the "
                            "kernel's computer when remote)"),
    },
}

#: The preferences that supply ``VisibilityPlotter`` arguments:
#: ``(group, key, argument)``.
ARGUMENT_KEYS = tuple((g, k, p.arg) for g in GROUPS for k, p in PREFS[g].items()
                      if p.arg is not None)


def builtin_defaults() -> Dict[str, Dict[str, Any]]:
    """The built-in defaults, as a preferences dict."""
    return {g: {k: p.default for k, p in PREFS[g].items()} for g in GROUPS}


def user_prefs_path() -> Path:
    """``$XDG_CONFIG_HOME/cubevis/prefs.json``, by default
    ``~/.config/cubevis/prefs.json``.  Read (and written by "Save my
    defaults…", where its *Save to* field starts) where the GUI is built: a remote kernel does not supply
    preferences of its own."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "cubevis" / "prefs.json"


PrefsArg = Union[None, bool, str, os.PathLike, Mapping[str, Any]]


@dataclass
class Prefs:
    """Preferences as resolved for one plotter.

    ``values``: every key of every group (built-in defaults where no file
    set one).  ``sources``: the files (or ``"prefs= argument"``) that
    supplied values, lowest first.  ``save_path``: the file in use, where
    saving goes without a path -- the override file when there is one, else
    the user file; None with ``prefs=False`` or a dict (saving then goes to
    the user file); the plotter sets it to the file last written.  ``problems``: what was
    ignored, and why."""
    values: Dict[str, Dict[str, Any]] = field(default_factory=builtin_defaults)
    sources: List[str] = field(default_factory=list)
    save_path: Optional[Path] = None
    problems: List[str] = field(default_factory=list)
    #: the user file this resolution used (for :func:`baseline_for`)
    user_path: Optional[Path] = None

    def get(self, group: str, key: str) -> Any:
        return self.values[group][key]

    def resolve(self, group: str, key: str, explicit: Any) -> Any:
        """*explicit* (an argument) if it is not None, else the preference."""
        return explicit if explicit is not None else self.values[group][key]

    def describe(self) -> str:
        """One line for the log / status area: which files were applied."""
        if not self.sources:
            return "preferences: built-in defaults"
        return "preferences: " + ", ".join(self.sources)


def _merge(prefs: Prefs, data: Any, source: str) -> bool:
    """Merge one layer (*data*, as read from *source*) into *prefs*.
    Returns whether it supplied any value."""
    if not isinstance(data, Mapping):
        prefs.problems.append(f"{source}: not a JSON object; ignored")
        return False
    fmt = data.get("format", FORMAT)
    if fmt != FORMAT:
        prefs.problems.append(f"{source}: format {fmt!r} is not {FORMAT!r}; ignored")
        return False
    schema = data.get("schema", SCHEMA)
    if not isinstance(schema, int) or schema > SCHEMA:
        prefs.problems.append(f"{source}: schema {schema!r} is newer than this cubevis "
                              f"({SCHEMA}); ignored")
        return False
    supplied = False
    for name in data:
        if name in ("format", "schema"):
            continue
        if name not in GROUPS:
            prefs.problems.append(f"{source}: unknown group {name!r} ignored")
            continue
        group = data[name]
        if not isinstance(group, Mapping):
            prefs.problems.append(f"{source}: {name!r} is not a JSON object; ignored")
            continue
        for key, value in group.items():
            spec = PREFS[name].get(key)
            if spec is None:
                prefs.problems.append(f"{source}: unknown preference {name}.{key} ignored")
                continue
            if value is None and spec.default is not None:
                continue                    # not set here
            try:
                prefs.values[name][key] = spec.check(value)
                supplied = True
            except PrefError as exc:
                prefs.problems.append(f"{source}: {name}.{key} = {value!r} ignored: {exc}")
    return supplied


def _read(path: Path, prefs: Prefs) -> Optional[Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        prefs.problems.append(f"{path}: cannot be read ({exc}); ignored")
        return None
    try:
        return json.loads(text)
    except ValueError as exc:
        prefs.problems.append(f"{path}: not valid JSON ({exc}); ignored")
        return None


def layer_defaults(prefs: PrefsArg = None) -> Dict[str, Any]:
    """What a preference-backed argument left at None comes to, by argument
    name: for the task layers' ``inp()``, which shows that value for an
    argument left at None (``prefs_module`` in
    ``scripts/sync_layers/project_layers.yaml``); None is still what the
    layer passes and saves in ``visplot.last``, so ``tget()`` keeps
    following the preferences.
    Quiet: problems are logged when the plotter is made, not on every
    ``inp()``."""
    resolved = load_prefs(prefs, quiet=True)
    out = {a: resolved.values[g][k] for g, k, a in ARGUMENT_KEYS}
    # prefs itself: the file in use, where "Save my defaults…" saves
    out["prefs"] = str(resolved.save_path or resolved.user_path)
    return out


def load_prefs(prefs: PrefsArg = None, *, env: Optional[Mapping[str, str]] = None,
               user_path: Optional[Path] = None, quiet: bool = False) -> Prefs:
    """Resolve the preference layers.

    *prefs*: the ``prefs=`` argument -- None (the user file, then
    ``$CUBEVIS_PREFS`` if set), a path (the user file, then that file), a
    dict (the user file, then the dict; nothing to save to), or False
    (built-in defaults only).  *env* and *user_path* are for tests;
    *quiet*: do not log (``layer_defaults``).
    """
    env = os.environ if env is None else env
    user_path = user_prefs_path() if user_path is None else Path(user_path)
    result = Prefs(user_path=user_path)

    override: PrefsArg = prefs
    if override is None:
        override = env.get(ENV) or None
    if override is False or (isinstance(override, str)
                             and override.strip().lower() in NONE_VALUES):
        if not quiet:
            _report(result)
        return result

    data = _read(user_path, result)
    if data is not None and _merge(result, data, str(user_path)):
        result.sources.append(str(user_path))
    result.save_path = user_path

    if isinstance(override, Mapping):
        if _merge(result, override, "prefs= argument"):
            result.sources.append("prefs= argument")
        result.save_path = None
    elif override is not None and override is not True:
        path = Path(os.path.expanduser(os.fspath(override)))
        data = _read(path, result)
        if data is not None and _merge(result, data, str(path)):
            result.sources.append(str(path))
        result.save_path = path               # saving writes the file in use
    if not quiet:
        _report(result)
    return result


def _report(prefs: Prefs) -> None:
    for problem in prefs.problems:
        log.warning("cubevis %s", problem)
    log.info("cubevis %s", prefs.describe())


def baseline_for(path: Union[str, os.PathLike], user_path: Optional[Path] = None
                 ) -> Dict[str, Dict[str, Any]]:
    """The layer below the file at *path* -- what it would be compared with
    when saving only what differs (agreed 2026-11-30): the built-in defaults
    for the user file; the built-in defaults with the user file (as it is
    now) for any other file, which is read as an override."""
    path = Path(os.path.expanduser(os.fspath(path)))
    user_path = user_prefs_path() if user_path is None else Path(user_path)
    if path.resolve() == user_path.resolve():
        return builtin_defaults()
    below = Prefs(user_path=user_path)
    data = _read(user_path, below)
    if data is not None:
        _merge(below, data, str(user_path))
    return below.values


def save_prefs(path: Union[str, os.PathLike], values: Mapping[str, Mapping[str, Any]],
               *, groups: Optional[tuple] = None,
               baseline: Optional[Mapping[str, Mapping[str, Any]]] = None) -> Dict[str, Any]:
    """Write *values* (``{"app": {...}, "panel": {...}}``) into the file at
    *path*, merged into what it already holds: only the *groups* given
    (default: those in *values*) are changed, and within them only the keys
    given, so an override file stays partial and "Save" from a panel on its
    own leaves the app group as it was.  Every value is checked first;
    nothing is written if one is not valid (:class:`PrefError`).  The write
    is atomic (a temporary file, then a rename).  Returns what the file
    holds now.

    *baseline* (:func:`baseline_for`): save only what differs from the
    layer below (agreed 2026-11-30) -- a value equal to it is not written,
    and a key the file had for it is removed, since a stale key would
    otherwise stay in force.  Later built-in defaults then reach every key
    the user never chose, and an override file stays partial.  A key put in
    the file by hand is still read; Save only leaves such a value out once
    it equals the layer below.  A group left empty is removed.
    """
    path = Path(os.path.expanduser(os.fspath(path)))
    groups = tuple(values) if groups is None else tuple(groups)
    checked: Dict[str, Dict[str, Any]] = {}
    for g in groups:
        if g not in GROUPS:
            raise PrefError(f"unknown preference group {g!r}")
        for key, value in (values.get(g) or {}).items():
            spec = PREFS[g].get(key)
            if spec is None:
                raise PrefError(f"unknown preference {g}.{key}")
            try:
                checked.setdefault(g, {})[key] = spec.check(value)
            except PrefError as exc:
                raise PrefError(f"{g}.{key} = {value!r}: {exc}") from None

    current: Dict[str, Any] = {}
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(current, dict):
            current = {}
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        # An unreadable file is replaced rather than merged into; say so.
        log.warning("cubevis preferences: %s could not be read (%s); rewriting it", path, exc)
        current = {}
    out: Dict[str, Any] = {"format": FORMAT, "schema": SCHEMA}
    for g in GROUPS:
        group = dict(current.get(g) or {}) if isinstance(current.get(g), dict) else {}
        for key, value in checked.get(g, {}).items():
            if baseline is not None and key in (baseline.get(g) or {}) \
                    and baseline[g][key] == value:
                group.pop(key, None)              # as the layer below: not written
            else:
                group[key] = value
        if group:
            out[g] = group
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".prefs-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=2, sort_keys=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return out


# ---- "Save my defaults…": from what the GUI shows to a file ----------- #

#: ``layout_rbg.active`` -> the ``layout`` preference
LAYOUT_BUTTONS = ("one", "side", "over", "grid")


def visible_slots(layout: str, order: List[str]) -> List[str]:
    """The panels on screen for *layout*, in screen order: none in Grid, the
    first in One, both otherwise.  *order*: slot ids in screen order
    (``display_order_source``; Panel A is whichever is first)."""
    if layout == "grid":
        return []
    if layout == "one":
        return list(order[:1])
    return list(order)


def choose_panel(source: str, slot: Optional[str], gui: Mapping[str, Any]) -> Optional[str]:
    """Which panel supplies the ``panel`` group (agreed 2026-11-27).

    *source* ``"panel"`` (``vp.save_prefs(panel=...)``): that panel, *slot*.
    The app-level Save (``"app"``): of the panels on screen, the one whose
    gear tab is open (``open_slot``), else the one whose tab was opened
    last (``last_slot``), else the first on screen.  A panel not on screen
    never supplies it; with none on screen (Grid) there is no panel group.
    """
    if source == "panel":
        return slot
    shown = visible_slots(gui.get("layout", "side"), list(gui.get("order") or []))
    for candidate in (gui.get("open_slot"), gui.get("last_slot")):
        if candidate in shown:
            return candidate
    return shown[0] if shown else None


#: preferences for which null is a value, not "not sent" (assemble_save)
_NONE_IS_A_VALUE = {("calibration", "scratch_dir")}


def assemble_save(source: str, slot: Optional[str], gui: Mapping[str, Any],
                  kernel: Mapping[str, Any]) -> Dict[str, Any]:
    """What "Save my defaults…" (or ``vp.save_prefs()``) writes.

    *gui*: what the page sent -- what only the browser knows (``layout``,
    ``pin_layout``, ``grid``: rows / cols / color / scale / speed / loop,
    ``panels``: ``{id: {kind, time_gaps, freq_gaps, pin}}``, ``order``,
    ``open_slot``, ``last_slot``).  *kernel*: what Python already has
    (``theme``, ``time_labels``, ``flag_*``: each sent to it when changed).

    Returns ``{"values", "groups", "panel", "skipped"}``: the values by
    group, the groups to write (``app`` and ``grid`` always; ``panel`` when
    a panel supplies it; *source* ``"standalone"``, vispanel's gear: the
    panel group only), the panel that did, and the values left out as
    not valid (never raised: a page out of step must not stop a save).

    Not written: ``sidebar_open`` (both Save buttons are in the sidebar,
    so it would always be saved open), ``compact_toolbar`` and the
    colormaps (no control in the GUI changes them); the file keeps what it
    has for these.  What the controls show is saved, staged edits not yet
    plotted included.
    """
    # "standalone": vispanel's gear (2026-12-05) -- one panel on its own
    # saves the panel group only, from that panel.
    standalone = (source == "standalone")
    panel = choose_panel("panel" if standalone else source, slot, gui)
    grid = gui.get("grid") or {}
    values: Dict[str, Dict[str, Any]] = {} if standalone else {
        "app": {"theme": kernel.get("theme"), "layout": gui.get("layout"),
                "pin_layout": gui.get("pin_layout")},
        "grid": {k: grid.get(k) for k in ("rows", "cols", "color", "scale", "speed", "loop")},
    }
    groups = [] if standalone else ["app", "grid"]
    if panel is not None:
        p = (gui.get("panels") or {}).get(panel) or {}
        values["panel"] = {
            "time_labels": kernel.get("time_labels"),
            "time_gaps": p.get("time_gaps"), "freq_gaps": p.get("freq_gaps"),
            "flag_display": kernel.get("flag_display"),
            "flag_color": kernel.get("flag_color"),
            "flag_show_flagged": kernel.get("flag_show_flagged"),
            "flag_flagged_color": kernel.get("flag_flagged_color"),
            "gear_pin": p.get("pin"),
        }
        groups.append("panel")
    # calibration on the fly (A1b): the scratch settings as the Calibration
    # drawer has them, when visplot can calibrate (sent as kernel["calibration"])
    cal = kernel.get("calibration")
    if cal and not standalone:
        values["calibration"] = {"scratch_gb": cal.get("scratch_gb"),
                                 "scratch_dir": cal.get("scratch_dir")}
        groups.append("calibration")
    skipped: List[str] = []
    for g in list(values):
        for key in list(values[g]):
            value = values[g][key]
            try:
                if value is None and (g, key) not in _NONE_IS_A_VALUE:
                    raise PrefError("not sent")
                values[g][key] = PREFS[g][key].check(value)
            except PrefError as exc:
                skipped.append(f"{g}.{key} ({exc})")
                del values[g][key]
    return {"values": values, "groups": tuple(groups), "panel": panel, "skipped": skipped}
