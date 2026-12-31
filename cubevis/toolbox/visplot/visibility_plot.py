"""
visibility_plot.py
==================
Abstract base class for ``VisibilityRaster`` and ``VisibilityScatter``.

Owns all infrastructure that is common to both plot types:

* Bokeh ``Model`` properties (``vr_id``, ``canvas_width``, ``canvas_height``,
  ``status_text``, ``is_rendering``)
* ``CommMgr``/``Comm`` channel setup with ``squash_queue=True``
* ``_state_source`` — a single-row ``ColumnDataSource`` holding all
  axis-dependent values read by ``CustomJS`` callbacks at call time, so
  that axis changes after page-load work without re-creating any JS
* Figure construction: tick formatters, info Div, hover tool, rerender
  trigger, axes-changed p2j handler
* ``enable_flagging`` — when True (default), adds the ``FlagTool`` /
  ``FlagTool(flag=False)`` ("Unflag") drag tools to the figure toolbar in
  place of a plain box-select. When False, no flag/unflag tooling is
  added at all — the figure only gets pan/wheel-zoom/box-zoom/reset/save,
  useful for astronomers who just want to inspect data with no
  flagging workflow in the way.
* ``update_axes()`` / ``_handle_update_axes()`` j2p handler
* ``rerender()`` public API skeleton
* ``_viewport_selection()`` — maps viewport extents to ``SelectionSpec``
* ``_format_probe()`` — formats a probe result dict as HTML

Subclass responsibilities
-------------------------
``_build_glyphs(fig)``
    Add plot-type-specific glyphs to the Bokeh figure.  Called once from
    ``_build()`` after the figure is created and sources are initialised.

``_render(selection, **kw)``
    Query the backend and update ``_image_source.data``.  Called by
    ``_build()``, ``rerender()``, and ``update_axes()``.

``_do_viewport_rerender(x0, x1, y0, y1)`` → dict
    Handle a pan/zoom viewport change.  Returns the ``p2j`` response dict
    ``{image, x0, x1, y0, y1}``.  Called from ``_handle_rerender()``.

``_handle_probe(message)`` → dict
    Handle a hover probe request.  Returns ``{label: str}``.

``_panel_spec()`` → PanelSpec
    Describe the panel: ranges, labels, aggregation resolution, and one
    ``ColorBand`` per value-to-color mapping.  ``_state_data()`` is
    derived from this, so the Bokeh chrome and the matplotlib export
    chrome read one description rather than two — see ``panel_spec``.
    Must be cheap; it runs on every ``_state_source`` push.

``_shade_for_export(viewport)`` → ndarray | None
    Re-shade from cached state at a given viewport, without re-querying
    the backend.  Feeds ``render_result()``.

Package location
----------------
``cubevis/cubevis/toolbox/visplot/visibility_plot.py``
"""

from __future__ import annotations

import abc
import asyncio
import logging
import math
import time
from typing import Optional, TYPE_CHECKING
from uuid import uuid4

import numpy as np

from bokeh.model import Model
from bokeh.core.properties import String, Int, Bool
from bokeh.models import (
    ColumnDataSource, CustomJS, CustomJSTickFormatter,
    Div, HoverTool, Button, InlineStyleSheet,
)
from bokeh.plotting import figure, show as bk_show
from bokeh.layouts import column, row

from cubevis.bokeh.tools._flag_tool import FlagTool

from ..gridplot.tick_format import TICK_FORMATTER_JS

#: Shared, idempotent busy-cursor overlay -- the CORE piece of what was
#: previously a single, plotter-only `cvSetBusy()` (see visibility_
#: plotter.py's own doPlot() script, which now delegates its overlay work
#: to this same function via `window.__cvSetBusy`, wrapping it with its
#: own plot_btn/reload_btn disabling). Exposed here, on `window`, so
#: _add_rerender_trigger()'s OWN independent CustomJS (below) -- which
#: fires on ordinary pan/zoom, not just a Plot press -- can show the
#: exact same busy indicator during a re-render round trip (2026-09, on
#: request: a pan/zoom re-render with no busy indicator at all was very
#: plausibly what looked like "cursor tracking has frozen" in earlier
#: testing -- hovering during the ~300ms-debounced round trip a pan/zoom
#: triggers found nothing wrong, just nothing visibly indicating a
#: request was in flight).
#:
#: Embedded verbatim into MULTIPLE independently-triggered CustomJS
#: scripts (this one included) rather than defined once and referenced,
#: because there is no reliable guarantee about which one runs first --
#: a user can pan/zoom a freshly-built panel before ever pressing Plot,
#: and `window.__cvSetBusy` must already exist when that happens. The
#: `window.X = window.X || function(){...}` idiom makes every copy a
#: no-op after the first one runs, matching this app's existing pattern
#: for other cross-script shared helpers (see __cvInstallSelectViewGuard).
#: Takes no button references (unlike the original) -- purely the
#: cursor/overlay, since the overlay already covers this app's one Bokeh
#: root (toolbar included), and callers that also want specific buttons
#: disabled (only doPlot() does) do that themselves around the call.
_CV_SET_BUSY_JS = """
window.__cvSetBusy = window.__cvSetBusy || function(on) {
    const OVERLAY_ID = '__cv_busy_overlay';
    const GIVE_UP_MS = 30000;
    // Reference counted (2026-09-30): several requests can be in flight at
    // once (both panels re-rendering after a flag or display change); the
    // first reply used to clear the busy state while the others were still
    // running.  setBusy(true) per request, setBusy(false) per reply.
    window.__cvBusyN = Math.max(0, (window.__cvBusyN || 0) + (on ? 1 : -1));
    on = window.__cvBusyN > 0;
    // Hand-offs between requests leave short idle moments -- e.g. the
    // FlagTool clears its busy state just before its (asynchronously
    // compiled) response callback starts the panel refresh.  Going idle is
    // therefore deferred briefly; a new request within the grace period
    // keeps the cursor busy without a flicker (2026-09-30).
    if (window.__cvBusyHide != null) { clearTimeout(window.__cvBusyHide); window.__cvBusyHide = null; }
    if (!on && !window.__cvBusyNow) {
        window.__cvBusyHide = setTimeout(function() {
            window.__cvBusyHide = null;
            window.__cvBusyNow = true;
            try { window.__cvBusyN = Math.max(0, window.__cvBusyN || 0);
                  window.__cvSetBusy(false); window.__cvBusyN = Math.max(0, window.__cvBusyN); }
            finally { window.__cvBusyNow = false; }
        }, 200);
        return;
    }
    if (window.__cvReleaseStuckDrag) window.__cvReleaseStuckDrag('setBusy(' + on + ')');
    if (window.__cvBusyTimer != null) {
        clearTimeout(window.__cvBusyTimer);
        window.__cvBusyTimer = null;
    }
    document.body.style.cursor = on ? 'progress' : '';
    let ov = document.getElementById(OVERLAY_ID);
    if (!on) {
        if (window.__cvBusyTrack != null) { clearInterval(window.__cvBusyTrack); window.__cvBusyTrack = null; }
        if (ov && ov.parentNode) ov.parentNode.removeChild(ov);
        return;
    }
    if (!ov) {
        ov = document.createElement('div');
        ov.id = OVERLAY_ID;
        // A visible "working" chip as well as the cursor (2026-09-30): the
        // OS only redraws the mouse cursor when the mouse moves, so after a
        // flag box or a checkbox click -- with the mouse at rest -- the
        // progress cursor could appear late or not at all.  The chip is
        // part of the page and shows on the next paint.
        if (!document.getElementById('__cv_busy_style')) {
            const st = document.createElement('style');
            st.id = '__cv_busy_style';
            st.textContent = '@keyframes __cvspin{to{transform:rotate(360deg)}}'
                + '#__cv_busy_chip{position:absolute;left:50%;top:46px;transform:translateX(-50%);'
                + 'display:flex;align-items:center;gap:8px;padding:3px 12px;border-radius:12px;'
                + 'background:rgba(30,30,46,0.85);color:#cdd6f4;font:12px system-ui,sans-serif;'
                + 'box-shadow:0 1px 6px rgba(0,0,0,0.45);pointer-events:none}'
                + '#__cv_busy_chip span.r{width:12px;height:12px;border-radius:50%;'
                + 'border:2px solid #89b4fa;border-top-color:transparent;'
                + 'animation:__cvspin 0.8s linear infinite}';
            document.head.appendChild(st);
        }
        const chip = document.createElement('div');
        chip.id = '__cv_busy_chip';
        chip.innerHTML = '<span class="r"></span><span>Working\u2026</span>';
        ov.appendChild(chip);
        document.body.appendChild(ov);
    }
    // Placed over the Bokeh roots' current box, and placed again every
    // 200 ms and on any scroll while it is up (2026-10-10).  Measured only
    // once, it was left behind when the page moved under it: a preset
    // switching to Over / Under after busy started, or the user scrolling
    // to the lower panel during a long Plot.  The plot that slid out from
    // under it then took the wheel / trackpad scroll as a zoom, which
    // started another long redraw.
    window.__cvBusyPlace = window.__cvBusyPlace || function() {
        const el = document.getElementById(OVERLAY_ID);
        if (!el) return;
        let where = 'left:0;top:0;width:100vw;height:100vh;';
        try {
            const roots = (window.Bokeh && Bokeh.index)
                ? (Bokeh.index.roots || Object.values(Bokeh.index)).map(function(e) { return e.model_view || e; })
                : [];
            let l = Infinity, t = Infinity, r = -Infinity, b = -Infinity;
            for (let i = 0; i < roots.length; i++) {
                const rel = roots[i] && roots[i].el;
                if (!rel || !rel.getBoundingClientRect) continue;
                const rc = rel.getBoundingClientRect();
                if (rc.width <= 0 || rc.height <= 0) continue;
                l = Math.min(l, rc.left);  t = Math.min(t, rc.top);
                r = Math.max(r, rc.right); b = Math.max(b, rc.bottom);
            }
            if (isFinite(l) && isFinite(t) && r > l && b > t) {
                where = 'left:' + l + 'px;top:' + t + 'px;'
                      + 'width:' + (r - l) + 'px;height:' + (b - t) + 'px;';
            }
        } catch (e) { /* keep the viewport fallback */ }
        const css = 'position:fixed;z-index:2147483647;'
                  + 'background:transparent;cursor:progress;' + where;
        if (el.style.cssText !== css) el.style.cssText = css;
    };
    if (!window.__cvBusyScrollHooked) {
        window.__cvBusyScrollHooked = true;
        document.addEventListener('scroll', function() { window.__cvBusyPlace(); }, true);
        window.addEventListener('resize', function() { window.__cvBusyPlace(); });
    }
    window.__cvBusyPlace();
    if (window.__cvBusyTrack == null)
        window.__cvBusyTrack = setInterval(function() { window.__cvBusyPlace(); }, 200);
    // Give-up watchdog (2026-10-09). Busy is abandoned only when nothing
    // can still clear it -- not after a fixed time.  A plain 30 s timer
    // cut a long averaged scatter's busy state short while Python was
    // still working on it.  After GIVE_UP_MS, and then every CHECK_MS, it
    // asks the page's CommMgr(s) (window.__cvCommMgrs, cubevisjs) whether a
    // request has been awaiting, for at least CHECK_MS, a reply that can
    // arrive -- connected or reconnecting; in-flight requests are replayed
    // after a reconnection.  If so, busy stays.  "At least CHECK_MS"
    // (2026-10-10): the timer restarts at every busy change, so the request
    // a real busy period waits on is always that old, while hover readouts
    // (requests too, sent continuously while the pointer moves) are not;
    // they must not keep a busy state alive that nothing will clear.  Busy with no such request means a reply that was
    // never going to clear it (a response callback that threw, transport
    // shut down, reconnection paused): give up.  Without the registry (an
    // older cubevisjs bundle) it gives up at GIVE_UP_MS as before.
    const CHECK_MS = 5000;
    const awaitingReply = function() {
        const mgrs = window.__cvCommMgrs;
        if (!mgrs || !mgrs.length) return false;
        for (let i = 0; i < mgrs.length; i++) {
            try {
                if (!mgrs[i].canReply()) continue;
                const waited = (typeof mgrs[i].oldestWaitMs === 'function')
                    ? mgrs[i].oldestWaitMs() >= CHECK_MS
                    : mgrs[i].inFlight() > 0;
                if (waited) return true;
            }
            catch (e) { /* an incompatible manager does not hold busy */ }
        }
        return false;
    };
    const watchdog = function() {
        window.__cvBusyTimer = null;
        if ((window.__cvBusyN || 0) <= 0) return;
        if (awaitingReply()) {
            window.__cvBusyTimer = setTimeout(watchdog, CHECK_MS);
            return;
        }
        window.__cvBusyN = 1;                    // give up: clear everything
        window.__cvSetBusy(false);
    };
    window.__cvBusyTimer = setTimeout(watchdog, GIVE_UP_MS);
};

// Stuck-drag safety net (2026-09, reported bug: pan tool re-activates on
// its own after a busy round trip, as soon as the cursor comes back near
// the plot -- no new click involved). Root cause: a drag/pan gesture's
// "am I still dragging" state is set by the mousedown that started it and
// is only cleared by a matching mouseup/pointerup -- and libraries that
// support dragging past the original element's edges (which Bokeh's own
// pan tool needs, to keep panning while the cursor is outside the plot)
// do this by listening for that mouseup globally, on `document`, for the
// duration of the gesture. If the button is actually released OUTSIDE the
// browser window (very plausible for "I exited the window" mid-drag, or
// mid-busy-overlay, since the overlay's whole footprint is what the user
// would have been dragging across), the page never receives ANY event for
// that release -- the gesture's global listener simply never fires -- so
// the tool's internal state stays "dragging" indefinitely. The next
// mousemove that lands back over the plot, even with no new mousedown, is
// then read as a continuation of that stale drag.
//
// Fix: dispatch a synthetic pointerup/mouseup on `document` -- reaching
// the same global listener a real release would have -- at every point
// where a real release could plausibly have gone unobserved (the pointer
// leaving the viewport, the window losing focus, the tab going hidden),
// plus on every busy-overlay transition as a fallback for the overlay's
// own click-absorbing footprint. A tool that is NOT mid-drag simply
// ignores this; it changes nothing when nothing was actually stuck.
// Installed once, guarded, since this whole script is re-embedded and
// re-run on every pan/zoom and every Plot press. Also guarded on
// `document`/`window` actually existing: this whole block is dead code
// outside a real browser, and at least one caller (test_checkbox_guard.py)
// evaluates this script's top-level definitions in a plain Node.js
// context with no DOM at all, expecting -- correctly -- that merely
// DEFINING this script never touches `document` (only actually CALLING
// `window.__cvSetBusy(...)` may). Everything before this addition already
// held to that (its own `document.*` calls are all safely inside
// `__cvSetBusy`'s function body, never reached at definition time); this
// block must hold to it too, not assume a browser.
if (typeof document !== 'undefined' && typeof window !== 'undefined'
        && !window.__cvBusyGuardInstalled) {
    window.__cvBusyGuardInstalled = true;
    window.__cvLastPointerX = 0;
    window.__cvLastPointerY = 0;
    document.addEventListener('mousemove', function(e) {
        window.__cvLastPointerX = e.clientX;
        window.__cvLastPointerY = e.clientY;
    }, true);
    window.__cvReleaseStuckDrag = function(reason) {
        const opts = {
            bubbles: true, cancelable: true,
            clientX: window.__cvLastPointerX, clientY: window.__cvLastPointerY,
        };
        try { document.dispatchEvent(new PointerEvent('pointerup', opts)); } catch (e) {}
        try { document.dispatchEvent(new MouseEvent('mouseup', opts)); } catch (e) {}
    };
    document.documentElement.addEventListener('mouseleave', function() {
        window.__cvReleaseStuckDrag('mouseleave');
    });
    window.addEventListener('blur', function() {
        window.__cvReleaseStuckDrag('blur');
    });
    document.addEventListener('visibilitychange', function() {
        if (document.hidden) window.__cvReleaseStuckDrag('visibilitychange');
    });
}
"""

if TYPE_CHECKING:
    from .visibility_reader import VisibilityReader
    from .selection import SelectionSpec
    from .data.reader import IdentityTables
    from .axes import Axis

log = logging.getLogger(__name__)

try:
    import datashader as ds
    import datashader.transfer_functions as tf
    HAS_DATASHADER = True
except ImportError:
    HAS_DATASHADER = False

# Serialise datashader's numba-parallel kernels across panel threads
# (see _numba_gate's docstring: concurrent entry aborts the process).
if HAS_DATASHADER:
    from . import _numba_gate
    _numba_gate.install()


# ---------------------------------------------------------------------------
# Module-level helpers (shared by raster and scatter)
# ---------------------------------------------------------------------------

def _composite_flag_mask(img32: np.ndarray, mask: np.ndarray, rgba: tuple) -> np.ndarray:
    """Paint *rgba* over *img32* wherever *mask* is True (in place).

    *mask* is resized (nearest) to the image when shapes differ.  Returns
    *img32*.  Byte order as ``_img_to_uint32``: R, G, B, A in memory.
    """
    if mask is None or img32 is None:
        return img32
    mask = np.asarray(mask, dtype=bool)
    h, w = img32.shape
    if mask.shape != (h, w):
        mh, mw = mask.shape
        if mh == 0 or mw == 0:
            return img32
        yi = (np.arange(h) * mh // h).clip(0, mh - 1)
        xi = (np.arange(w) * mw // w).clip(0, mw - 1)
        mask = mask[np.ix_(yi, xi)]
    if not mask.any():
        return img32
    px = np.frombuffer(bytes(bytearray(rgba[:4])), dtype=np.uint32)[0]
    img32[mask] = px
    return img32


def _gaps_closed(label: str, closed) -> str:
    """*label* with "(gaps closed)" after the name and before any unit
    ("Time (gaps closed) [s]"), when *closed* says the axis has its gaps
    closed: the axis label keeps the name, drops the unit and adds the
    date (PanelSpec.axis_label), so the note must sit in the name.
    (Raster and scatter, #36.)"""
    if not closed:
        return label
    i = label.find(" [")
    return (label[:i] + " (gaps closed)" + label[i:]) if i >= 0 else label + " (gaps closed)"


def _img_to_uint32(img) -> np.ndarray:
    """Convert a Datashader Image or PIL RGBA Image to a Bokeh uint32 array.

    Returns ``(H, W) uint32`` whose bytes are **R, G, B, A in memory
    order** — the layout ``figure.image_rgba`` hands to canvas
    ``ImageData``, and the layout ``matplotlib.imshow`` reads back via a
    ``uint8`` view.  The result is always C-contiguous, so
    ``out.view(np.uint8).reshape(H, W, 4)`` is safe on it.

    Reason about this in memory order, not numerically.  On a
    little-endian machine the same bytes read as ``0xAABBGGRR`` and on
    big-endian as ``0xRRGGBBAA``; neither is a useful thing to assert.

    ``datashader.tf.shade()`` returns a Datashader ``Image`` — an
    ``xr.DataArray`` subclass already in this layout — so
    ``np.asarray(img)`` gives the ``(H, W) uint32`` directly.  A PIL
    ``Image`` in mode ``"RGBA"`` (uint8, used by unit tests) is likewise
    already RGBA, so packing it is a plain copy.

    NOTE: the uint32 branch returns a *view* of its input when that input
    is already contiguous, where this function previously always copied.
    No current caller mutates the result in place — raster's ``_render``
    and ``_shade_viewport`` only push it into a ``ColumnDataSource``, and
    ``VisibilityScatter._shade_all_layers`` does its in-place alpha
    rewrite on a separate ``np.array(img, dtype=np.uint32)`` that still
    copies — but a future one must copy first.

    HISTORY: the PIL branch used to write B, G, R, A, producing
    BGRA-in-memory — R and B transposed relative to what ``image_rgba``
    consumes.  Test-only, so nothing user-visible was wrong, but any test
    asserting color through this path was asserting a mirrored answer,
    and the old docstring's "0xAARRGGBB" described that same wrong
    layout.  Datashader's actual output was verified empirically
    (2026-08): shading ``cmap=["#FF0000", "#0000FF"]`` yields bytes
    ``[255, 0, 0, 255]`` and ``[0, 0, 255, 255]``.
    """
    arr = np.asarray(img)
    if arr.dtype == np.uint32:
        # No-op when already contiguous; present so callers may rely on
        # the uint8 view above unconditionally.
        return np.ascontiguousarray(arr)
    if arr.ndim == 3 and arr.shape[2] == 4 and arr.dtype == np.uint8:
        h, w = arr.shape[:2]
        out  = np.empty((h, w), dtype=np.uint32)
        out.view(np.uint8).reshape(h, w, 4)[:] = arr   # PIL is already RGBA
        return out
    raise ValueError(
        f"_img_to_uint32: unrecognised input — shape={arr.shape}, "
        f"dtype={arr.dtype}"
    )


def _json_num(v):
    """Coerce a backend probe value to a JSON-safe number, or ``None``.

    Backend ``probe_*_pixel`` results carry numpy scalars, and a
    non-finite float is not representable in JSON: ``json.dumps`` emits a
    bare ``NaN``/``Infinity`` token that the browser's ``JSON.parse``
    rejects, taking down the whole p2j response rather than just the one
    field.  Every numeric value placed under a probe envelope's
    ``"probe"`` key goes through here first.
    """
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _axis_label(axis: "Axis") -> str:
    """Format a display label for a bare ``Axis``, with unit suffix.

    DEPRECATED for plot code.  A bare ``Axis`` cannot know whether the
    backend actually plotted it — ``Axis.CHANNEL`` is routinely resolved
    as frequency — so labelling from the enum is how an axis came to read
    "Channel" with ticks in Hz.  Plot classes must use
    ``self._x_info`` / ``self._y_info``, which carry the axis that was
    really plotted.

    Retained only for callers that legitimately have no selection context
    (e.g. populating a dropdown of choices, where the label describes the
    option rather than a rendered axis).
    """
    from .axes import AxisInfo
    return AxisInfo.direct(axis).display_label()


# ---------------------------------------------------------------------------
# Base class
# ---------------------------------------------------------------------------

#: A default panel title longer than this is put on two lines.
TITLE_WRAP_CHARS = 64
#: Title font size on one line (Bokeh's own default) and on two.
TITLE_FONT_SIZE = "13px"
TITLE_FONT_SIZE_TWO_LINE = "11px"


def wrap_title(text: str, limit: int = TITLE_WRAP_CHARS) -> str:
    """Put a long default title on two lines.

    Default titles are built from parts joined by two spaces -- "Phase
    RMS XX, Phase RMS YY  vs  UV Distance  (slope removed, per scan x
    whole band)" -- and with the statistic's settings in them they no
    longer fit above a side-by-side panel (the end was cut off,
    2026-10-06).  A title longer than *limit* is broken at whichever of
    those joins leaves the two lines most nearly equal; one that has no
    join, or already contains a line break, is returned as it is.  The
    caller shows a two-line title in ``TITLE_FONT_SIZE_TWO_LINE``.
    """
    if not text or len(text) <= limit or "\n" in text:
        return text
    best = None
    start = 0
    while True:
        j = text.find("  ", start)
        if j < 0:
            break
        left, right = text[:j].rstrip(), text[j:].lstrip()
        if left and right:
            # "vs" belongs with what follows it, and so does the dash
            # before what the selection is narrowed to (_titled).
            if left.endswith((" vs", "\u2014")) or left in ("vs", "\u2014"):
                pass
            else:
                score = max(len(left), len(right))
                if best is None or score < best[0]:
                    best = (score, left, right)
        start = j + 2
    if best is None:
        return text
    return f"{best[1]}\n{best[2]}"


def title_font_size(text: str) -> str:
    """The font size for a panel title: smaller when it has two lines."""
    return TITLE_FONT_SIZE_TWO_LINE if text and "\n" in text else TITLE_FONT_SIZE


CURSOR_PLACEHOLDER_HTML = "<i>Hover over the plot to inspect a pixel</i>"
"""What a panel's cursor readout shows before anything has been probed.

Also what it is put back to when that panel is replotted (the plotter's
plot-response handler): a readout left over from the previous plot --
"Amplitude: ..." under a panel that now shows Phase RMS -- describes a
plot that is no longer there.
"""


def x_label_orientation(ticks) -> str:
    """Bokeh's label orientation for a raster's x axis: "vertical" when
    every label is drawn (at most 30) and they are more than 3 characters
    long (the antenna matrix, a small array's baselines), else
    "horizontal".  The Plot response (cvIntegerTicks) uses the same rule."""
    n = len(ticks) if ticks else 0
    if 0 < n <= 30 and max(len(str(t)) for t in ticks) > 3:
        return "vertical"
    return "horizontal"


class VisibilityPlot(Model):
    """Abstract Bokeh Model base for visibility plot components.

    Concrete subclasses: ``VisibilityRaster``, ``VisibilityScatter``.

    Parameters
    ----------
    backend : VisibilityReader
        Opened reader.  In local sessions this is a
        ``LocalVisibilityReader`` wrapping an ``MSv2Backend`` or
        ``MSv4Backend``; in remote sessions it is a
        ``RemoteReductionContext`` that satisfies the same protocol.
    selection : SelectionSpec
        Data selection.
    y_dim : Axis
        Native axis for the plot y dimension.
    x_dim : Axis
        Native axis for the plot x dimension.
    width, height : int
        Canvas dimensions in pixels.
    title : str | None
        Figure title; ``None`` → subclass generates from axes.
    headless : bool
        Build the data substrate but no browser chrome.  ``_render()``
        runs and ``_state_source`` is populated -- so ``render_result()``
        and therefore the PNG export path work normally -- but no
        ``figure``, glyphs, tick formatters, hover, or flag tools are
        created, and ``self._fig`` is ``None``.

        For a pipeline export this skips work whose only consumer is a
        browser that will never exist.  ``comm_mgr`` is independently
        optional (see below), so a headless panel is also comm-free.

    comm_mgr :
        ``CommMgr`` from the active ``BokehAppContext``.  Auto-retrieved
        when ``None``.
    enable_flagging : bool
        Whether to add the ``FlagTool`` / ``FlagTool(flag=False)``
        ("Unflag") drag tools to this figure's toolbar.  Defaults to
        ``True``.  Set ``False`` to build a plot with no flagging
        workflow at all — e.g. a quick-look tool for astronomers who
        only want to inspect data.  When ``False``, ``register_select_callback``
        can still be called but nothing in the browser will ever trigger
        it, since no select/flag gesture tool is present.
    compact_toolbar : bool
        Whether the figure's toolbar auto-hides until the mouse is over
        the plot (``bokeh.models.Toolbar.autohide``).  Defaults to
        ``True``.  Purely a client-side Bokeh behavior — no server-side
        state, no JS beyond what Bokeh already provides.
    defer_initial_render : bool
        If ``True``, construct the figure without querying the backend —
        a blank placeholder image with sane (non-degenerate) axis ranges
        is used instead, reusing each subclass's existing degenerate/empty
        fallback path. The first real ``update_axes()`` or ``rerender()``
        call (neither of which ever defers) performs the actual query.
        Defaults to ``False``. Used to construct a panel object — e.g. a
        slot's inactive kind — without paying its query/render cost until
        it actually becomes active; see decision 11 in the grid/iteration
        design notes.
    """

    # Bokeh Model properties (synced to JavaScript via Bokeh serialisation)
    vr_id         = String(default="",   help="Unique ID for this instance")
    canvas_width  = Int(default=900,     help="Canvas width in pixels")
    canvas_height = Int(default=600,     help="Canvas height in pixels")
    status_text   = String(default="",   help="Status / hover label text")
    is_rendering  = Bool(default=False,  help="True while a re-render is in flight")

    # How a time axis is labelled: "utc" (time of day; the axis label
    # carries the date) or "elapsed" (from the first sample).  HRS A0,
    # 2026-10-11.  Set per instance by the constructor's ``time_labels=``
    # (the plotter passes its own); ``set_time_labels`` changes it later.
    _time_labels: str = "utc"

    def set_time_labels(self, mode: str) -> None:
        """Label time axes and readouts as ``"utc"`` or ``"elapsed"``."""
        if mode not in ("utc", "elapsed"):
            raise ValueError(f"time_labels must be 'utc' or 'elapsed', not {mode!r}")
        self._time_labels = mode
        self._update_state_source()

    def __init__(
        self,
        backend: "VisibilityReader",
        selection: "SelectionSpec",
        y_dim: "Axis",
        x_dim: "Axis",
        width: int  = 900,
        height: int = 600,
        title: Optional[str] = None,
        comm_mgr=None,
        headless=False,
        cursor_source=None,
        enable_flagging: bool = True,
        compact_toolbar: bool = True,
        defer_initial_render: bool = False,
        time_labels: str = "utc",
        title_context_fn=None,
        **kwargs,
    ) -> None:
        kwargs.setdefault("vr_id",         str(uuid4())[:8])
        kwargs.setdefault("canvas_width",  width)
        kwargs.setdefault("canvas_height", height)
        super().__init__(**kwargs)

        # Auto-wrap a bare XArrayReader so that self._backend always
        # satisfies the VisibilityReader protocol.  This lets callers pass
        # an MSv2Backend or MSv4Backend directly (the common case in tests
        # and notebooks) without requiring an explicit LocalVisibilityReader
        # construction step.  The wrapper is lightweight — pure delegation
        # with no caching — so there is no runtime cost beyond one extra
        # call frame per query.  Inline imports avoid circular-import risk
        # since LocalVisibilityReader → reader, but reader ↛ visibility_plot.
        from .data.reader import XArrayReader
        from .local_visibility_reader import LocalVisibilityReader
        if isinstance(backend, XArrayReader):
            backend = LocalVisibilityReader(backend)
        self._backend   = backend
        self._selection = selection
        self._y_dim     = y_dim
        self._x_dim     = x_dim
        # Seeded direct; _render() re-resolves against the backend once
        # the subclass has finished wiring itself up.
        from .axes import AxisInfo as _AxisInfo
        self._x_info = _AxisInfo.direct(x_dim)
        self._y_info = _AxisInfo.direct(y_dim)
        self._width     = width
        self._height    = height
        self._title     = title   # None → subclass auto-generates
        # What the selection has narrowed to one of (field, SPW, antenna or
        # baseline), appended to a default title by _titled(): set by the
        # plotter (VisibilityPlotter._title_context), None elsewhere.
        #
        # Both are constructor arguments (2026-12-14) because the panel
        # renders and builds its figure inside this constructor: set as
        # attributes afterwards (as the plotter used to), the first state
        # push, tick spacing, axis labels and title were made without
        # them -- a saved time_labels="elapsed" default came up with the
        # switch on Elapsed but the plots in UTC.
        self._title_context_fn = title_context_fn
        if time_labels not in ("utc", "elapsed"):
            raise ValueError(f"time_labels must be 'utc' or 'elapsed', not {time_labels!r}")
        self._time_labels = time_labels
        self._enable_flagging = enable_flagging
        self._compact_toolbar = compact_toolbar
        self._defer_initial_render = defer_initial_render

        # Coordinate extents — set by _render()
        self._x_range: tuple[float, float] = (0.0, 1.0)
        self._y_range: tuple[float, float] = (0.0, 1.0)

        # Cached static hover-probe identity tables (scans, baseline->
        # antenna mapping, per-SPW frequency arrays) -- see
        # _ensure_identity_tables/_match_identity below. None until the
        # first probe or render that needs them; refetched only when
        # the (selection, polarization) cache key changes.
        self._identity_tables: Optional["IdentityTables"] = None
        self._identity_tables_key = None

        # CommMgr / Comm
        # Set before _build() runs; see the early return there.
        self._headless = bool(headless)

        if comm_mgr is None and not self._headless:
            # Convenience for standalone use: adopt an existing app
            # context's CommMgr when one is already around.
            #
            # Gated on headless because BokehInit.get_app_context()
            # *creates* a context when none exists -- it logs "creating a
            # BokehAppContext due to a BokehInit.get_app_context() call".
            # A pipeline export would otherwise manufacture browser
            # plumbing and open Comms against it for a figure that is
            # never built.
            try:
                from cubevis.bokeh import BokehInit
                ctx = BokehInit.get_app_context()
                comm_mgr = ctx.comm_mgr if ctx is not None else None
            except Exception:
                comm_mgr = None
        self._comm_mgr = comm_mgr
        self._comm = None
        # Shared by self._comm and self._flag_comm below (see the two
        # open() calls' `lock=` argument): CommMgr._handle_request holds
        # this for the full handler-call-through-reply-send critical
        # section, so a scaling/colorize/probe request on self._comm and
        # a flag/unflag request on self._flag_comm -- two different
        # comm_ids, each independently throttled on the send side, so
        # NEITHER comm's own per-comm_id "one pending at a time" check
        # stops them from being in flight simultaneously -- can't run
        # concurrently against this same instance's shared render/
        # selection state once any of their handlers become async and
        # yield via asyncio.to_thread (see visibility_scatter.py's
        # colorize/scaling handlers). Today, with every handler still
        # fully synchronous, this lock is never actually contended --
        # nothing else can run while a synchronous handler has the one
        # shared event loop anyway -- so it costs nothing now and is
        # exactly what's needed the moment that stops being true.
        self._render_lock = asyncio.Lock()
        if self._comm_mgr is not None:
            try:
                self._comm = self._comm_mgr.open(
                    description=self._comm_description(),
                    squash_queue=True,
                    lock=self._render_lock,
                )
            except Exception as exc:
                log.warning("%s: could not open Comm: %s",
                            type(self).__name__, exc)

        # Separate, dedicated Comm for flag/unflag traffic. The main
        # self._comm above uses squash_queue=True (appropriate for
        # high-frequency hover/probe traffic, where only the latest
        # matters) — sharing it for flagging would risk a rapid second
        # flag-box message silently squashing/replacing an earlier one
        # still waiting in the queue before Python ever sees it. Each
        # comm is queued independently, so this also means flag/unflag
        # round-trips never wait behind probe/rerender traffic either.
        #
        # It still shares self._render_lock with self._comm, though —
        # that's about serializing actual handler EXECUTION against this
        # instance's own state, an entirely separate concern from the
        # send-side queuing/squashing above, which only ever governs
        # when a message goes out, not what runs once it's received.
        self._flag_comm = None
        if enable_flagging and self._comm_mgr is not None:
            try:
                self._flag_comm = self._comm_mgr.open(
                    description=f"{self._comm_description()} flagging",
                    squash_queue=False,
                    lock=self._render_lock,
                )
            except Exception as exc:
                log.warning("%s: could not open flagging Comm: %s",
                            type(self).__name__, exc)

        # Per-instance message IDs — uuid strings registered on the Comm
        # and passed into CustomJS args so JS calls comm.send(msg_id, ...).
        # Using uuids (rather than fixed strings like "vr_probe") means
        # multiple VisibilityPlot instances on the same page each have
        # unique routing, matching the cubevis convention established in
        # toolbox/iclean/_ui.py (InteractiveCleanUI).
        self._msg_probe    = str(uuid4())
        self._msg_rerender = str(uuid4())
        self._msg_axes     = str(uuid4())
        self._msg_select   = str(uuid4())

        self._select_callback    = None
        self._cursor_source_ref  = cursor_source  # shared CDS for linked cursor

        # Bokeh sources — created in _build()
        self._image_source: Optional[ColumnDataSource] = None
        self._state_source: Optional[ColumnDataSource] = None
        self._fig      = None
        self._info_div: Optional[Div] = None
        self._legend_content: Optional[Div] = None
        self._colorbar_content: Optional[Div] = None
        # The viewport (x0, x1, y0, y1) of the last pan/zoom re-render the
        # browser asked for, i.e. what it shows; None at full extent.
        # vispanel's export() draws this (2026-12-03): with no Bokeh server
        # the browser's ranges never reach Python otherwise.
        self._last_viewport: Optional[tuple] = None
        # Called (no arguments, on the event loop) after each pan/zoom
        # re-render; and the re-renders running in a worker thread now, so a
        # caller drawing from the panel's state can wait for none (vispanel's
        # companion picture, 2026-12-05).
        self._on_rerendered = None
        self._rerenders_in_flight = 0
        self._info_column = None
        self._layout   = None

        # FlagTool / Unflag instances — created in _build() only when
        # enable_flagging=True.  None otherwise.
        self._flag_tool   = None
        # FlagDB v2: overlays to composite ([(flag_view, rgba), ...]) and
        # "pending state changed; re-query before the next draw".  Both set
        # by FlagController.push_state().
        self._flag_overlays: list = []
        self._flag_stale = False
        self._unflag_tool = None

        self._build()
        if self._comm is not None:
            self._register_comm_handlers()

    # ------------------------------------------------------------------
    # Abstract interface — subclasses must implement
    # ------------------------------------------------------------------

    @abc.abstractmethod
    def _comm_description(self) -> str:
        """Short description string for the Comm channel."""

    @abc.abstractmethod
    def _effective_title(self) -> str:
        """Return the figure title string (auto-generated or user-set)."""

    def _titled(self, text: str) -> str:
        """*text* (a default title, before wrap_title) followed by what
        the selection is narrowed to, e.g. "  \u2014  1642+689, SPW 1,
        DA41&DV01" (pre-preview feedback #24, debug-0003): PNGs saved
        while stepping through fields, SPWs, antennas or baselines can
        then be told apart, since the export has the titles but not the
        status line.  The double spaces let wrap_title break there."""
        fn = getattr(self, "_title_context_fn", None)
        try:
            ctx = fn() if fn else ""
        except Exception:                   # a title must never break a render
            ctx = ""
        return f"{text}  \u2014  {ctx}" if ctx else text

    @abc.abstractmethod
    def _render(self, selection: "SelectionSpec", **kwargs) -> None:
        """Query the backend and update ``_image_source.data``.

        Must also update ``self._x_range``, ``self._y_range``, and call
        ``self._update_state_source()`` at the end.
        """

    @abc.abstractmethod
    def _build_glyphs(self) -> None:
        """Add plot-type-specific glyphs to ``self._fig``.

        Called once from ``_build()`` after the figure and sources exist.
        ``_image_source`` and ``_state_source`` are guaranteed to be set.
        """

    @abc.abstractmethod
    def _do_viewport_rerender(
        self, x0: float, x1: float, y0: float, y1: float
    ) -> dict:
        """Handle a pan/zoom viewport change; return p2j response dict.

        Returns
        -------
        dict
            ``{image: ndarray, x0, x1, y0, y1}``
        """

    @abc.abstractmethod
    def _handle_probe(self, message: dict) -> dict:
        """Handle a ``'vr_probe'`` j2p message; return ``{label: str}``."""

    @abc.abstractmethod
    def _panel_spec(self) -> "PanelSpec":
        """Describe this panel: geometry, labels, and color bands.

        Must be cheap — plain attribute reads and values already computed
        during ``_render()``.  It is called on every ``_state_source``
        push, so anything expensive here (a re-query, a re-shade) is a
        per-interaction cost.  The pixels are deliberately not part of
        this; see ``render_result()``.

        Replaces the old ``_state_data_extra()`` hook, which returned
        raw Bokeh column dicts.  Returning a structured spec instead is
        what lets the matplotlib export path consume the same
        description the JS chrome does.
        """

    def _shade_for_export(
        self, viewport: "Optional[tuple[float, float, float, float]]" = None
    ) -> "Optional[np.ndarray]":
        """Shade this panel at *viewport* and return ``(H, W) uint32``.

        Must not re-query the backend — it operates on whatever the last
        ``_render()`` cached, which is what makes an export from the GUI
        instant and guarantees it shows the data the user is looking at
        rather than a fresh query that might differ.

        Default returns ``None`` (nothing renderable).  Subclasses
        override.
        """
        return None

    def render_result(
        self, viewport: "Optional[tuple[float, float, float, float]] " = None
    ):
        """Return a ``RenderedPanel``: this panel's spec plus its pixels.

        The unit the export compositor consumes, produced identically by
        a headless render and by the GUI's Export button.  ``viewport``
        is ``(x0, x1, y0, y1)``; ``None`` means full extent.  The GUI
        path must supply it — with no Bokeh server, a pan or zoom done in
        the browser never reaches Python, so the Python-side ranges are
        stale the moment the user touches the plot.
        """
        from ..gridplot.panel_spec import RenderedPanel
        spec = self._panel_spec()
        if spec.status != "ok":
            return RenderedPanel(spec=spec, image=None, viewport=viewport)
        # Mappings are attached here rather than in _panel_spec because
        # building one costs a histogram plus a few hundred interpolation
        # samples: negligible beside a shade, but far too much to pay on
        # every _state_source push.
        spec = spec.with_bands(self._bands_with_mappings(spec, viewport))
        return RenderedPanel(
            spec     = spec,
            image    = self._shade_for_export(viewport),
            viewport = viewport,
        )

    def _bands_with_mappings(self, spec, viewport=None):
        """Return *spec*'s bands with ``mapping``/``peak_density`` filled.

        Default is a no-op; subclasses override.  The mapping must be
        built from the same reference array the shade uses, or the
        colorbar will label the image with a curve the image was not
        drawn with — which is worse than no colorbar at all.
        """
        return spec.bands

    def _register_extra_comm_handlers(self) -> None:
        """Register additional j2p handlers beyond the base set.

        Called from ``_register_comm_handlers()``.  Default is a no-op.
        """

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def figure(self):
        """The raw Bokeh ``Figure`` object."""
        return self._fig

    @property
    def flagging_enabled(self) -> bool:
        """Whether this instance was built with the Flag/Unflag drag tools."""
        return self._enable_flagging

    @property
    def layout(self):
        """Bokeh column layout for embedding: the figure, plus the
        cursor readout / legend / colorbar (see ``_build()``'s info
        widgets comment for why these stay here rather than living in a
        ``VisibilityPlotter``'s sidebar)."""
        return self._layout

    def colorbar_html(self) -> str:
        """HTML colorbar(s) for the current render, or ``""``.

        Built from the same ``ColorBand``s and ``ScalarMapping``s the PNG
        export uses (``_panel_spec()`` / ``_bands_with_mappings()``), so
        the live bar and an exported one cannot disagree.  ``""`` before
        the first render, for a categorical-only scatter, or if anything
        goes wrong -- a colorbar is never worth failing a render for.
        """
        from .info_panel import colorbar_html
        try:
            spec = self._panel_spec()
            if spec is None or spec.status != "ok":
                return ""
            return colorbar_html(self._bands_with_mappings(spec))
        except Exception as exc:                       # noqa: BLE001
            log.debug("colorbar_html failed: %s", exc)
            return ""

    def _update_colorbar(self) -> str:
        """Refresh ``_colorbar_content`` from the current render.

        Python-side only, like ``_update_legend()``: in the browser the
        text arrives via a response payload (``colorbar_html`` field)
        that the client applies.  Returns the HTML so a caller building
        such a payload need not read it back.
        """
        html = self.colorbar_html()
        if self._colorbar_content is not None:
            self._colorbar_content.text = html
            self._colorbar_content.visible = bool(html)
        return html

    def show(self) -> None:
        """Open the figure in a browser tab / render inline in a notebook."""
        bk_show(self._layout)

    def register_select_callback(self, callback) -> None:
        """Register a Python callable to receive box-select events.

        Called by ``VisibilityPlotter`` after constructing both widget
        instances.  The callback receives::

            {"x0": float, "x1": float, "y0": float, "y1": float,
             "flag": bool, "panel": "raster"|"scatter",
             "at_pixel_res": bool,
             "tool": "flag_box"|"unflag_box"}

        The box is now sent regardless of zoom level (``at_pixel_res``
        tells the callback whether the box is actually at/past 1:1 pixel
        resolution) — the callback is responsible for deciding whether to
        record a flag and for reporting back to the user either way (see
        ``VisibilityPlotter._handle_box_select`` / ``_notify``), rather
        than the browser silently dropping below-resolution boxes.

        Parameters
        ----------
        callback : async callable
            ``async def`` function accepting one dict argument.

        Note
        ----
        If this instance was built with ``enable_flagging=False`` the
        callback is still registered on the Comm channel, but nothing in
        the browser will ever send ``_msg_select`` — no flag/unflag tool
        is present on the figure — so the callback simply never fires.
        """
        self._select_callback = callback
        if self._flag_comm is not None:
            self._flag_comm.register(self._msg_select, callback)

    def _add_flag_tools(self) -> None:
        """Add the Flag / Unflag drag tools that fire a j2p on box-close.

        Replaces the previous plain ``BoxSelectTool``-based flagging stub.
        Only called from ``_build()`` when ``enable_flagging=True``.

        Both instances share this panel's dedicated flagging ``Comm``
        (``self._flag_comm`` — separate from the panel's main ``_comm``,
        see ``__init__``) and ``_msg_select`` —
        a single Python handler (registered via
        ``register_select_callback``) distinguishes flag vs. unflag using
        the ``flag`` field in the j2p payload, exactly as
        ``VisibilityPlotter._handle_box_select`` already expects.
        Box-zoom (``tools="pan,wheel_zoom,box_zoom,reset,save"`` in
        ``_build()``) is unaffected — it's a separate tool and stays on
        every figure regardless of ``enable_flagging``.
        """
        # Cosmetic only (informational field in the j2p payload) — derives
        # "raster"/"scatter" from the subclass's "visibility raster" /
        # "visibility scatter" comm description rather than requiring a
        # dedicated abstract method.
        panel_name = self._comm_description().rsplit(" ", 1)[-1]

        common = dict(
            comm         = self._flag_comm,
            msg_id       = self._msg_select,
            panel        = panel_name,
            image_source = self._image_source,
            state_source = self._state_source,
        )
        self._flag_tool   = FlagTool(flag=True,  **common)
        self._unflag_tool = FlagTool(flag=False, **common)
        self._fig.add_tools(self._flag_tool, self._unflag_tool)

    def update_axes(
        self,
        y_dim: Optional["Axis"] = None,
        x_dim: Optional["Axis"] = None,
        title: Optional[str] = None,
    ) -> None:
        """Change the plot axes and re-render in place.

        Sends ``'vr_axes_changed'`` p2j so the browser updates the Bokeh
        Figure's axis label text (which cannot be driven via CDS alone).

        Parameters
        ----------
        y_dim, x_dim : Axis | None
            New axis.  ``None`` keeps the current value.
        title : str | None
            New figure title.  ``None`` keeps or auto-generates.
        """
        self._last_viewport = None        # a new render is drawn at full extent
        changed = False
        if y_dim is not None and y_dim != self._y_dim:
            self._y_dim = y_dim;  changed = True
        if x_dim is not None and x_dim != self._x_dim:
            self._x_dim = x_dim;  changed = True
        if title is not None:
            self._title = title;  changed = True

        # A never-yet-rendered (defer_initial_render=True) panel must
        # render on its first update_axes() call even if the caller passes
        # its own current axes back unchanged — e.g. "this slot's inactive
        # kind just became active." See decision 11 in the grid/iteration
        # design notes; self._agg is None only in that pre-first-render
        # state, never after (including on legitimately empty selections —
        # see each subclass's own degenerate-agg fallback).
        if self._agg is None:
            changed = True

        if not changed:
            return

        self._render(self._selection)
        self._notify_axes_changed()

    def rerender(
        self,
        x_range: Optional[tuple[float, float]] = None,
        y_range: Optional[tuple[float, float]] = None,
        new_selection: Optional["SelectionSpec"] = None,
    ) -> None:
        """Re-render without changing axes.

        Viewport change (pan/zoom)
            Pass ``x_range`` and/or ``y_range``.

        Selection change
            Pass ``new_selection``.  Does NOT permanently replace
            ``self._selection``.

        No args
            Full re-render with the existing selection.
        """
        self._last_viewport = None        # a new render is drawn at full extent
        if new_selection is not None:
            self._render(new_selection)
        elif x_range is not None or y_range is not None:
            xr = x_range or self._x_range
            yr = y_range or self._y_range
            self._last_viewport = (xr[0], xr[1], yr[0], yr[1])
            resp = self._do_viewport_rerender(xr[0], xr[1], yr[0], yr[1])
            self._image_source.data = {
                "image": [resp["image"]],
                "x":     [resp["x0"]],
                "y":     [resp["y0"]],
                "dw":    [resp["x1"] - resp["x0"]],
                "dh":    [resp["y1"] - resp["y0"]],
            }
        else:
            self._render(self._selection)

    # ------------------------------------------------------------------
    # Internal: _state_source
    # ------------------------------------------------------------------

    def _state_data(self) -> dict:
        """Build the full ``_state_source.data`` dict.

        Derived from ``_panel_spec()`` rather than assembled here, so the
        JS chrome and the matplotlib export chrome read one description
        instead of two.  See ``panel_spec`` for why that matters; the
        short version is that a field added for the browser becomes
        visible to the exporter for free, and neither can drift without
        the other noticing.

        ``PanelSpec.to_state_data()`` emits exactly the historical key
        set, so this is a pure refactor from the browser's point of view.
        """
        return self._panel_spec().to_state_data()

    def _axis_flags(self) -> tuple[bool, bool]:
        """``(x_is_time, y_is_time)`` — shared by both subclasses' specs."""
        from .axes import Axis
        return (self._x_dim == Axis.TIME, self._y_dim == Axis.TIME)

    # ------------------------------------------------------------------
    # Axis resolution
    # ------------------------------------------------------------------

    _axis_info_warned: set = set()
    """Reader class names already warned about missing ``axis_info``."""

    def _refresh_axis_info(self, selection=None) -> None:
        """Re-resolve ``_x_info`` / ``_y_info`` from the backend.

        Called at the top of each subclass's ``_render()``, which is the
        one place that knows both the current axes and the current
        selection, and which every axis- or selection-changing path
        already funnels through.  Resolving here rather than inside
        ``_panel_spec()`` matters: the backend counts partitions to
        decide whether ``Axis.CHANNEL`` is unique, and ``_panel_spec()``
        runs on every ``_state_source`` push.

        Falls back to a direct, un-substituted resolution when the
        backend does not implement ``axis_info`` — a remote reduction
        context satisfies the reader protocol structurally and may not
        have been updated.  The fallback loses only the CHANNEL
        substitution, which is what the old behaviour was anyway.
        """
        from .axes import AxisInfo
        sel = selection if selection is not None else self._selection
        resolve = getattr(self._backend, "axis_info", None)
        if resolve is None:
            # Log once per reader class.  This fallback produces the
            # pre-AxisInfo behaviour, which looks correct -- the plot
            # renders, the label just names the requested axis rather
            # than the plotted one.  It stayed hidden exactly that way
            # when LocalVisibilityReader (which narrows XArrayReader to
            # the display protocol) was not given the new method.  A
            # fallback indistinguishable from success is worse than none.
            cls = type(self._backend).__name__
            if cls not in VisibilityPlot._axis_info_warned:
                VisibilityPlot._axis_info_warned.add(cls)
                log.warning(
                    "%s does not implement axis_info(); axis labels will "
                    "name the requested axis rather than the one actually "
                    "plotted (Axis.CHANNEL will read 'Channel' even when "
                    "frequency is on the axis)", cls,
                )
            self._x_info = AxisInfo.direct(self._x_dim)
            self._y_info = AxisInfo.direct(self._y_dim)
            self._sync_axis_labels()
            return
        try:
            self._x_info = resolve(self._x_dim, sel, self._QUERY_PATH)
            self._y_info = resolve(self._y_dim, sel, self._QUERY_PATH)
        except Exception as exc:
            log.warning("axis_info failed (%s); using unresolved labels", exc)
            self._x_info = AxisInfo.direct(self._x_dim)
            self._y_info = AxisInfo.direct(self._y_dim)
        self._sync_axis_labels()

    def apply_refresh(self, level) -> None:
        """Recompute only as much as *level* requires.

        The point of the ladder (see ``refresh.py``) is that a caller can
        ask for the minimum and get it.  A palette change is a
        ``SHADE``: it alters no rows, no aggregation and no extent, so
        re-querying 30 million points for it is pure waste.

        ``CHROME`` does nothing here -- chrome is either browser-side or
        already applied by the caller.  ``SHADE`` and ``AGGREGATE``
        delegate to ``_reshade()``, which subclasses implement over their
        cached state.  ``QUERY`` is the only level that reaches the
        backend.
        """
        from .refresh import RefreshLevel
        if level <= RefreshLevel.CHROME:
            return
        if level <= RefreshLevel.AGGREGATE:
            self._reshade()
            return
        self._render(self._selection)
        self._update_state_source()

    def _reshade(self) -> None:
        """Re-shade from cached state; no backend query.

        Default is a no-op so a subclass without a cheap path degrades to
        "nothing visibly happens" rather than to a silent full re-query.
        Both concrete subclasses override.
        """
        log.debug("%s has no _reshade(); ignoring refresh",
                  type(self).__name__)

    _QUERY_PATH = "columns"
    """Which backend query path this plot uses; see ``axis_info``.

    Capability is per-path: ``query_columns`` returns a real channel
    index while ``query_raster`` does not, so a plot must say which one
    it will call or the resolved label will not match the values drawn.
    """

    _theme: str = "dark"
    """Theme the panel's palette was resolved for; set by VisibilityPlotter."""

    def _theme_hint(self) -> str:
        """Theme the pixels were shaded for, for ``PanelSpec.theme``.

        Set by ``VisibilityPlotter`` alongside the palette, so a
        ``RenderedPanel`` carries the background its ramps were
        conditioned against and ``export_png`` can default to it.
        """
        return getattr(self, "_theme", "dark")

    def _sync_axis_labels(self) -> None:
        """Push the resolved labels onto the live Bokeh figure.

        ``_build()`` sets ``x_axis_label``/``y_axis_label`` once, from the
        seeded direct resolution, before the backend has been consulted.
        Re-resolving in ``_refresh_axis_info`` updates only the Python
        object, so without this the figure title keeps saying "Channel"
        while the status bar correctly says "Frequency".  Axis labels are
        plain Bokeh properties, so assigning them propagates to the
        browser through the normal document patch.
        """
        fig = getattr(self, "_fig", None)
        if fig is None:
            return                      # headless, or pre-_build
        try:
            spec = self._panel_spec()
            fig.xaxis.axis_label = spec.axis_label("x")
            fig.yaxis.axis_label = spec.axis_label("y")
        except Exception as exc:        # pragma: no cover
            log.debug("could not sync axis labels: %s", exc)

    @property
    def x_label(self) -> str:
        """Display label for the x axis actually plotted."""
        return self._x_info.display_label()

    @property
    def y_label(self) -> str:
        """Display label for the y axis actually plotted."""
        return self._y_info.display_label()

    def axis_notes(self) -> list[str]:
        """Substitution notes for either axis, for status/export display."""
        return [i.note for i in (self._x_info, self._y_info) if i.note]

    def _update_state_source(self) -> None:
        """Push current state into ``_state_source`` (no-op before build)."""
        if self._state_source is not None:
            self._state_source.data = self._state_data()

    # ------------------------------------------------------------------
    # Internal: build
    # ------------------------------------------------------------------

    def _build(self) -> None:
        if not HAS_DATASHADER:
            raise ImportError(
                "datashader is required for VisibilityPlot subclasses.\n"
                "Install: pip install datashader"
            )

        # Initial data query (sets _x_range, _y_range, _image_source) —
        # skipped when defer_initial_render=True; see that parameter's
        # docstring and decision 11 in the grid/iteration design notes.
        self._render(self._selection, defer=self._defer_initial_render)

        x0, x1 = self._x_range
        y0, y1 = self._y_range

        # State source — created after _render() so _state_data() has ranges
        self._state_source = ColumnDataSource(data=self._state_data())

        if self._headless:
            # Everything below builds browser chrome: a figure, glyphs,
            # tick formatters, hover, and the flag tools.  None of it
            # contributes a pixel to the data area -- Datashader has
            # already produced the RGBA array -- so an export path pays
            # for it and uses none of it.
            #
            # The cut is here rather than earlier because _render() and
            # _state_source are the substrate render_result() reads:
            # _render fills _x_range/_y_range/_image_source, and the
            # state dict is derived from _panel_spec().  Both are pure
            # Python and need no browser.
            self._fig = None
            return

        # Figure
        self._fig = figure(
            title         = self._effective_title(),
            width         = self._width,
            height        = self._height,
            x_range       = (x0, x1),
            y_range       = (y0, y1),
            x_axis_label  = self._panel_spec().axis_label("x"),
            y_axis_label  = self._panel_spec().axis_label("y"),
            tools         = "pan,wheel_zoom,box_zoom,reset,save",
            # Off until its toolbar button is clicked (2026-10-10): active,
            # a trackpad or wheel scroll over a plot zoomed it instead of
            # scrolling the page, and started a redraw -- reported while
            # scrolling to the lower panel of Over / Under during a long
            # Plot (trackpad momentum carries on after the overlay is
            # gone).  Clicking it in one panel turns it on in the other
            # (the toolbar sync in VisibilityPlotter).
            active_scroll = None,
        )
        # Client-side only (bokeh.models.Toolbar.autohide) — no server
        # round-trip, no JS beyond what Bokeh already generates for it.
        self._fig.toolbar.logo = None
        self._fig.toolbar.autohide = self._compact_toolbar
        # A long default title comes back from _effective_title() on two
        # lines (wrap_title); show those a little smaller.
        if self._fig.title is not None:
            self._fig.title.text_font_size = title_font_size(self._fig.title.text)

        # Subclass adds its glyphs (image_rgba, scatter, etc.)
        self._build_glyphs()

        # Shared tick formatters reading from _state_source
        # Tick formatting lives in tick_format so the matplotlib export
        # chrome can produce byte-identical labels from Python.  Do not
        # inline a copy back here -- test_tick_format asserts this module
        # does not define its own, because a local copy would let the
        # browser and exported PNGs drift while the parity tests kept
        # passing against the shared string.
        self._fig.yaxis.formatter = CustomJSTickFormatter(
            args={"state": self._state_source,
                  "axis_key": "y_is_time", "t0_key": "y_t0",
                  "scale_key": "y_scale", "cat_key": "y_cat",
                  "day_key": "y_day0", "runs_key": "y_runs"},
            code=TICK_FORMATTER_JS,
        )
        self._fig.xaxis.formatter = CustomJSTickFormatter(
            args={"state": self._state_source,
                  "axis_key": "x_is_time", "t0_key": "x_t0",
                  "scale_key": "x_scale", "cat_key": "x_cat",
                  "day_key": "x_day0", "runs_key": "x_runs"},
            code=TICK_FORMATTER_JS,
        )
        # An axis drawn in whole positions (a raster's Baseline axis) has
        # labels only at whole numbers: keep its ticks there.  The Plot
        # response handler (cvIntegerTicks) does the same when the axes
        # change later.
        try:
            spec = self._panel_spec()
            from ..gridplot.tick_format import set_time_ticker
            for axes, ticks, is_utc in (
                    (self._fig.xaxis, spec.x_ticks,
                     spec.x_is_time and spec.time_labels == "utc"),
                    (self._fig.yaxis, spec.y_ticks,
                     spec.y_is_time and spec.time_labels == "utc")):
                for ax in axes:
                    if hasattr(ax.ticker, "min_interval"):
                        ax.ticker.min_interval = 1 if ticks else 0
                    # A UTC time axis ticks on whole seconds / minutes /
                    # hours (base 60); cvIntegerTicks does the same.
                    if hasattr(ax.ticker, "base"):
                        set_time_ticker(ax.ticker, is_utc)
                    # Every label when there are few (antenna matrix, HRS
                    # H7); the Plot response (cvIntegerTicks) does the same.
                    if hasattr(ax.ticker, "desired_num_ticks"):
                        n = len(ticks) if ticks else 0
                        ax.ticker.desired_num_ticks = n if 0 < n <= 30 else 6
            # Every label shown along x and longer than a few characters
            # (antenna names): written upright, or they run into each
            # other.  cvIntegerTicks does the same after a Plot.
            for ax in self._fig.xaxis:
                ax.major_label_orientation = x_label_orientation(spec.x_ticks)
        except Exception:
            log.debug("could not set tick spacing", exc_info=True)

        # Info widgets: cursor readout, categorical legend, colorbar.
        #
        # Redesigned three times this session (2026-09). First: a "show
        # one, both or none, in either order" choice replacing the
        # original fixed-height, two-button-toggle strip. Second: the
        # first redesign's outer scrolling wrapper (a generous 40vh cap)
        # is gone, and the cursor readout -- which that version left with
        # NO height cap at all, a real regression from the ORIGINAL
        # design, which always capped it -- is bounded again. Each of the
        # three widgets now has its OWN small FIXED height with its own
        # overflow-y:auto (same pattern the original cursor strip always
        # used -- a small internal scrollbar within a small fixed box,
        # never an open-ended one), so the panel's total height is
        # bounded by construction rather than a percentage-of-viewport
        # guess. Third (this version): the actual, confirmed root cause
        # of "the colorbar renders narrower than the plot" (reported
        # three times; the first two attempts -- removing an outer
        # wrapper's overflow, then adding explicit width/box-sizing to
        # these Divs' OWN styles -- did not fix it). Traced directly in
        # Bokeh 3.10's own compiled JS (bokeh-widgets.js, MarkupView.
        # render()): every Div wraps its HTML content in an internal
        # element it creates itself -- `div({class: 'bk-clearfix', style:
        # {display: 'inline-block'}})` -- and that inline-block sizing is
        # hardcoded there, invisible to and unreachable by anything set
        # on the model's own `styles` property (which only ever reaches
        # the OUTER element Bokeh builds for the widget as a whole).
        # inline-block shrinks to fit its content's natural width
        # regardless of the outer wrapper's width, which is exactly this
        # bug. `_CLEARFIX_FULL_WIDTH_CSS` below overrides it with an
        # `!important` rule targeting that exact class, attached via the
        # model's `stylesheets` property (a full stylesheet reaching the
        # widget's own shadow root, unlike `styles`) -- `!important` in a
        # stylesheet rule beats a plain (non-!important) inline style,
        # which is what Bokeh's own hardcoded `style: {display: ...}`
        # is, so this is a CSS-specification guarantee, not a guess. See
        # info_panel.py's module docstring for the fuller history,
        # including why an under-the-figure per-panel home (rather than
        # VisibilityPlotter's sidebar) was kept from the first redesign.
        #
        # The CHECKLIST that picks which of the three show, and the
        # rotate button that reorders them, live in this panel's own
        # gear tab (VisibilityPlotter wires them directly to the three
        # widgets built here; see wire_info_display()).
        #
        # Built here, in the shared base class, so raster and scatter
        # panels both get all three -- raster never receives legend text
        # (no colorize-by-axis) and its Div just stays empty (and its
        # gear tab's checklist has no "Legend" entry at all -- see
        # info_panel.ITEM_LABELS).
        from .info_panel import ITEM_HEIGHTS

        _clearfix_full_width = InlineStyleSheet(css=(
            ".bk-clearfix { display: block !important; "
            "width: 100% !important; box-sizing: border-box !important; }"
        ))

        _STRIP_MARGIN = 5          # Bokeh's default margin for a Div

        def _item_style(extra):
            return {
                "font-size":   "11px",
                "padding":     "4px 8px",
                # Theme via CSS custom properties (set on the page root by
                # the Light/Dark toggle, inherited into shadow DOM): any
                # later re-send of these styles carries the variable, not a
                # baked-in dark color, so the strip can never revert to
                # dark in light mode.
                "background":  "var(--cv-info-bg, #1e1e2e)",
                "overflow-y":  "auto",
                # The full width less Bokeh's default 5 px margin on each
                # side (2026-10-14).  A plain 100% (the 2026-09 guard
                # against a color bar narrower than its plot) made each
                # strip 5 px wider than its panel, so the plot area always
                # had a few pixels to scroll sideways.
                "width":       f"calc(100% - {2 * _STRIP_MARGIN}px)",
                "box-sizing":  "border-box",
                **extra,
            }

        self._info_div = Div(
            text        = CURSOR_PLACEHOLDER_HTML,
            visible     = True,
            sizing_mode = "stretch_width",
            height      = ITEM_HEIGHTS["cursor"],
            stylesheets = [_clearfix_full_width],
            styles      = _item_style({
                "font-family": "monospace",
                "color":       "var(--cv-info-fg, #cdd6f4)",
            }),
        )
        self._legend_content = Div(
            text="", visible=False, sizing_mode="stretch_width",
            height=ITEM_HEIGHTS["legend"],
            stylesheets=[_clearfix_full_width],
            styles=_item_style({}),
        )
        # Filled on demand (colorbar_html()), never per render: for a
        # raster it costs a histogram of the whole aggregation, which a
        # pan/zoom re-render should not pay.
        self._colorbar_content = Div(
            text="", visible=False, sizing_mode="stretch_width",
            height=ITEM_HEIGHTS["colorbar"],
            stylesheets=[_clearfix_full_width],
            styles=_item_style({"color": "var(--cv-info-fg, #cdd6f4)"}),
        )
        self._info_column = column(
            self._info_div, self._legend_content, self._colorbar_content,
            sizing_mode="stretch_width",
            styles={"gap": "2px"},
        )
        self._layout = column(
            self._fig, self._info_column,
            sizing_mode="stretch_width",
        )

        # Wiring
        self._add_hover_tool()
        if self._comm is not None:
            self._add_rerender_trigger()
            self._add_axes_changed_handler()
            if self._enable_flagging:
                self._add_flag_tools()

    # ------------------------------------------------------------------
    # Internal: hover tool
    # ------------------------------------------------------------------

    def _add_hover_tool(self) -> None:
        if self._comm is not None:
            self._add_comm_hover()
        else:
            self._add_static_hover()

    def _add_static_hover(self) -> None:
        self._fig.add_tools(HoverTool(
            tooltips=[("x", "$x{0.5g}"), ("y", "$y{0.5g}")],
        ))

    def _add_comm_hover(self) -> None:
        """HoverTool sending the probe message via the Comm channel."""
        info_div    = self._info_div
        comm        = self._comm
        msg_probe   = self._msg_probe
        vr_id       = self.vr_id   # unique per-figure ID
        hover_js = CustomJS(
            args={"info_div": info_div, "comm": comm,
                  "cursor_src": self._cursor_source_ref,
                  "fig_id": vr_id},
            code=f"""
const now = Date.now();
// Namespaced per fig_id (2026-09, found while investigating a reported
// "cursor tracking stops updating after colorizing categorically" bug):
// this was previously a single window-level timestamp SHARED by every
// panel's hover tool, so rapid movement across two panels -- or even
// within one, this throttle's whole point -- could make one panel's
// hover suppress the OTHER panel's next probe for up to 120ms. The
// server-side probe handler itself was directly tested and confirmed
// correct in both continuous and categorical modes, so this did not
// turn out to explain that report, but it is a real bug in its own
// right and worth fixing regardless.
window._cvLastProbe = window._cvLastProbe || {{}};
if (window._cvLastProbe[fig_id] && (now - window._cvLastProbe[fig_id]) < 120) return;
window._cvLastProbe[fig_id] = now;
const x = cb_data.geometry.x;
const y = cb_data.geometry.y;
if (x == null || y == null) return;
if (cursor_src) cursor_src.data = {{x: [x], y: [y], fig: [fig_id]}};
comm.send('{msg_probe}', {{x: x, y: y}}, function(resp) {{
    if (resp && resp.label) info_div.text = resp.label;
}});
""",
        )
        self._fig.add_tools(HoverTool(
            callback  = hover_js,
            tooltips  = None,
            renderers = self._fig.renderers,
        ))

    # ------------------------------------------------------------------
    # Internal: pan/zoom rerender trigger
    # ------------------------------------------------------------------

    def _add_rerender_trigger(self) -> None:
        """Attach range callbacks for pan/zoom re-render via Comm."""
        image_source = self._image_source
        state_source = self._state_source
        comm         = self._comm

        msg_rerender = self._msg_rerender
        rerender_js = CustomJS(
            args={
                "image_source": image_source,
                "state":        state_source,
                "comm":         comm,
                "x_range":      self._fig.x_range,
                "y_range":      self._fig.y_range,
                "fig":          self._fig,
            },
            code=_CV_SET_BUSY_JS + f"""
// One debounce timer PER FIGURE (keyed by this figure's message id): a
// single shared timer let one panel's re-render cancel another's when two
// figures change together (e.g. both refreshed after a flag operation).
window._cvRerenderTimers = window._cvRerenderTimers || {{}};
// Busy starts when the debounce timer is ARMED, not when it fires, and is
// counted once per armed timer (re-arming only restarts it). A change that
// arrives while a Plot response is being applied therefore holds the busy
// state through the debounce and the re-render, however long the browser
// takes between the two; previously only a fixed 450 ms bridge covered that
// gap, and on a slower machine the cursor went idle before an averaged
// scatter's re-render had drawn (2026-10-09).
//
// The figure's size changing (layout Side / Over, a preset, the sidebar
// toggle) triggers this too, and every request carries the figure's size:
// the panel renders at the size it is drawn at.  It rendered at its
// construction size, so a scatter in Over / Under was drawn with bins
// twice as wide and half as tall as the screen pixels (2026-10-09).  A
// redraw asked for by a size change alone is skipped while the figure is
// not on screen (the other kind in a slot, the other layout).
window._cvRerenderRange = window._cvRerenderRange || {{}};
const _sizeOnly = (cb_obj === fig);
if (window._cvRerenderTimers['{msg_rerender}']) {{
    clearTimeout(window._cvRerenderTimers['{msg_rerender}']);
    if (!_sizeOnly) window._cvRerenderRange['{msg_rerender}'] = true;
}} else {{
    window._cvRerenderRange['{msg_rerender}'] = !_sizeOnly;
    window.__cvSetBusy(true);
}}
window._cvRerenderTimers['{msg_rerender}'] = setTimeout(function() {{
    window._cvRerenderTimers['{msg_rerender}'] = null;
    const sizeOnly = !window._cvRerenderRange['{msg_rerender}'];
    window._cvRerenderRange['{msg_rerender}'] = false;
    if (sizeOnly) {{
        let shown = true;
        try {{
            const v = Bokeh.index.find_one_by_id(fig.id);
            shown = !!(v && v.el && v.el.isConnected && v.el.getClientRects().length > 0);
        }} catch (e) {{ /* keep: redraw */ }}
        if (!shown) {{ window.__cvSetBusy(false); return; }}
    }}
    const x0 = x_range.start, x1 = x_range.end;
    const y0 = y_range.start, y1 = y_range.end;
    comm.send('{msg_rerender}',
        {{x0: x0, x1: x1, y0: y0, y1: y1,
          // the plot frame, which the image fills (the figure less its axes)
          w: fig.inner_width > 0 ? fig.inner_width : fig.width,
          h: fig.inner_height > 0 ? fig.inner_height : fig.height,
          size_only: sizeOnly}},
        function(resp) {{
            // Clear busy only after the new image has been PAINTED: two
            // animation frames after the data change (the first frame runs
            // Bokeh's render, the second follows the paint).  Clearing it
            // first left a visible gap between "not busy" and the plot
            // actually changing (2026-09-30).
            const done = function() {{
                requestAnimationFrame(function() {{
                    requestAnimationFrame(function() {{ window.__cvSetBusy(false); }});
                }});
            }};
            if (!resp || resp.image == null) {{ done(); return; }}
            image_source.data['image'] = [resp.image];
            image_source.data['x']     = [resp.x0];
            image_source.data['y']     = [resp.y0];
            image_source.data['dw']    = [resp.x1 - resp.x0];
            image_source.data['dh']    = [resp.y1 - resp.y0];
            image_source.change.emit();
            done();
        }}
    );
}}, 300);
""",
        )
        # Start as well as end (issue #48): a box zoom dragged out to the
        # right or top edge of the plot moves only the start, and with
        # "end" alone it was never redrawn -- Python went on holding the
        # previous view while the browser showed another.  A change of
        # both arrives as two calls; the debounce above makes them one.
        for rng in (self._fig.x_range, self._fig.y_range):
            rng.js_on_change("start", rerender_js)
            rng.js_on_change("end", rerender_js)
        self._fig.js_on_change("width", rerender_js)
        self._fig.js_on_change("height", rerender_js)

    # ------------------------------------------------------------------
    # Internal: axes-changed p2j handler (pre-wired at page-load)
    # ------------------------------------------------------------------

    def _add_axes_changed_handler(self) -> None:
        """No-op placeholder — previously used js_on_change on _state_source.

        In cubevis's file-serve + websocket architecture Bokeh model mutations
        from Python handlers are not propagated to the browser.  Axis label,
        title, and viewport updates after a Plot press are instead returned in
        the handler response payload and applied by the JS ``doPlot`` callback
        in ``VisibilityPlotter``.  See ``_notify_axes_changed``.
        """
        pass

    def _notify_axes_changed(self) -> None:
        """Called by ``update_axes`` after a successful re-render.

        In cubevis's file-serve + websocket architecture, Bokeh model
        mutations from Python handlers are not propagated to the browser.
        Axis label, title, and viewport updates are therefore returned in
        the ``_handle_plot`` response payload and applied by the JS
        ``doPlot`` callback in ``VisibilityPlotter``.

        This method calls ``_update_state_source`` to keep ``_state_source``
        consistent (tick formatters and other JS that read from it will
        reflect the new axis state on the next pan/zoom rerender).
        """
        self._update_state_source()

    # ------------------------------------------------------------------
    # Internal: CommMgr handler registration
    # ------------------------------------------------------------------

    def _register_comm_handlers(self) -> None:
        self._comm.register(self._msg_probe,    self._handle_probe)
        self._comm.register(self._msg_rerender, self._handle_rerender_async)
        self._register_extra_comm_handlers()
        if self._select_callback is not None and self._flag_comm is not None:
            self._flag_comm.register(self._msg_select, self._select_callback)

    # ------------------------------------------------------------------
    # j2p handlers (base)
    # ------------------------------------------------------------------

    async def _handle_rerender_async(self, message: dict, context=None) -> dict:
        import time as _t
        t0 = _t.perf_counter()
        stale = bool(getattr(self, "_flag_stale", False))
        self._rerenders_in_flight += 1
        self._redraw_note = ""
        self._redraw_prefix = ""
        try:
            out = await asyncio.to_thread(self._handle_rerender, message)
        finally:
            self._rerenders_in_flight -= 1
        note = getattr(self, "_redraw_prefix", "") + getattr(self, "_redraw_note", "")
        log.info("visplot timing: %s redraw %.2f s%s%s", type(self).__name__.replace("Visibility", ""),
                 _t.perf_counter() - t0, " (after a flag change)" if stale else "",
                 f": {note}" if note else "")
        self._notify_rerendered()
        return out

    async def _handle_rerender_async_unlogged(self, message: dict, context=None) -> dict:
        """Comm entry point: run the (possibly long) re-render in a worker
        thread.  Run on the event loop, a redraw that re-reads data (after a
        flag or display change, a large selection) blocked the websocket
        heartbeat -- the browser declared the connection dead after 10 s and
        reconnected (2026-09-30).  The comm already serializes this panel's
        requests under its render lock, so there is no concurrent use of the
        panel's state."""
        self._rerenders_in_flight += 1
        try:
            out = await asyncio.to_thread(self._handle_rerender, message)
        finally:
            self._rerenders_in_flight -= 1
        self._notify_rerendered()
        return out

    def _notify_rerendered(self) -> None:
        """After a pan/zoom re-render, on the event loop: ``_on_rerendered``
        if one is set (vispanel's companion picture follows the view,
        2026-12-05).  Its failure is logged, never the re-render's."""
        cb = self._on_rerendered
        if cb is None:
            return
        try:
            cb()
        except Exception:                                   # noqa: BLE001
            log.warning("_on_rerendered failed", exc_info=True)

    def set_pixel_size(self, width, height) -> bool:
        """Render at *width* x *height* screen pixels from now on: the
        figure's current size, sent by the browser with every Plot and
        redraw request (2026-10-09).  Returns True if the size changed.
        Values that are missing or implausibly small are ignored."""
        try:
            w, h = int(width), int(height)
        except (TypeError, ValueError):
            return False
        if w < 10 or h < 10 or (w, h) == (self._width, self._height):
            return False
        old = (self._width, self._height)
        self._width, self._height = w, h
        self._pixel_size_changed(*old)
        return True

    def _pixel_size_changed(self, old_width: int, old_height: int) -> None:
        """Hook: adapt whatever depends on the pixel size, which was
        *old_width* x *old_height* (nothing by default)."""
        return None

    def _handle_rerender(self, message: dict) -> dict:
        """Route pan/zoom rerender to subclass ``_do_viewport_rerender``."""
        if self._flag_stale or getattr(self, "_overlays_stale", False):
            # What is drawn must change though the view does not: the image
            # last pushed for this view is out of date (the scatter answers
            # a request for the view just drawn with it).
            self._last_push = None
        resized = self.set_pixel_size(message.get("w"), message.get("h"))
        if message.get("size_only") and not resized:
            return {}          # the figure is the size it was drawn at
        x0 = float(message["x0"])
        x1 = float(message["x1"])
        y0 = float(message["y0"])
        y1 = float(message["y1"])
        if message.get("size_only") and self._redraw_current_view_on_resize:
            # A size change keeps the browser's view, so a size-only request
            # names the view this panel drew last -- unless a Plot has drawn
            # a new one since that the browser has not installed yet: a
            # preset that changes the layout resizes the figure while its
            # Plot is still running, and the request carries the previous
            # view's ranges (on the ngVLA benchmark MS, a vs-CHANNEL range
            # for a vs-UVDIST plot).  Drawing that range re-binned every
            # sample for an image about to be replaced, and replaced the
            # Plot's full-extent reference with one for the wrong range, so
            # the redraw that follows re-binned again (2026-12-13, two
            # ~3 s passes per preset change).  Draw the current view at the
            # new size instead; the Plot's response then moves the browser
            # to that view, and asks for what has just been drawn.
            cur = getattr(self, "_current_viewport", None) or (
                tuple(self._x_range) + tuple(self._y_range))
            if not all(abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
                       for a, b in zip(cur, (x0, x1, y0, y1))):
                x0, x1, y0, y1 = (float(v) for v in cur)
                self._redraw_prefix = "size change during a Plot, drawn for its view: "
        self._last_viewport = (x0, x1, y0, y1)
        if self._flag_stale and getattr(self, "_selection", None) is not None:
            # Pending flags changed since this panel's data were read: re-read
            # at full extent (rebuilding cached aggregates/references under
            # the new state) before drawing the requested viewport.
            if not self._prepare_stale_render(x0, x1, y0, y1):
                self._render(self._selection)
            self._overlays_stale = False
        elif getattr(self, "_overlays_stale", False):
            # Only the flag overlays changed (e.g. "Show flagged data"
            # toggled): the drawn data did not, so do not re-read them.
            self._overlays_stale = False
            self._refresh_flag_overlays()
        return self._do_viewport_rerender(x0, x1, y0, y1)

    #: Size-only redraws whose ranges are not the panel's current view are
    #: drawn for the current view (see _handle_rerender).  The scatter only:
    #: its redraws re-bin the samples; a raster's are cheap.
    _redraw_current_view_on_resize = False

    def _refresh_flag_overlays(self) -> None:
        """Recompute whatever this panel caches for its flag overlays
        (nothing by default: the scatter queries them per image)."""
        return None

    def _prepare_stale_render(self, x0: float, x1: float, y0: float, y1: float) -> None:
        """Hook: called before the full-extent re-read that a pending-flag
        change triggers, with the viewport that will be drawn right after.
        Return True when the panel has prepared itself so that the
        viewport draw alone is correct (the full-extent re-read is then
        skipped); False (default) to re-read at full extent first."""
        return False

    def _parse_axis(self, message: dict, key: str) -> "Optional[Axis]":
        """Parse an Axis enum member from a j2p message dict by key.

        Helper for subclass ``_handle_update_axes_*`` handlers so they
        don't each need to duplicate the try/except KeyError pattern.
        """
        from .axes import Axis
        name = message.get(key)
        if name is None:
            return None
        try:
            return Axis[name]
        except KeyError:
            log.warning("%s._parse_axis: unknown Axis %r",
                        type(self).__name__, name)
            return None

    # ------------------------------------------------------------------
    # Internal: viewport selection narrowing
    # ------------------------------------------------------------------

    def _viewport_selection(
        self,
        x_range: Optional[tuple[float, float]],
        y_range: Optional[tuple[float, float]],
    ) -> "SelectionSpec":
        """Return base selection tightened to viewport extents."""
        from .axes import Axis
        sel = self._selection.copy()

        def _apply(axis: "Axis", lo: float, hi: float) -> None:
            if axis == Axis.TIME:
                sel.time_range = (lo, hi)
            elif axis in (Axis.FREQUENCY, Axis.CHANNEL):
                sel.freq_range = (lo, hi)

        if x_range is not None:
            _apply(self._x_dim, *x_range)
        if y_range is not None:
            _apply(self._y_dim, *y_range)
        return sel

    # ------------------------------------------------------------------
    # Formatting (shared; subclasses may extend)
    # ------------------------------------------------------------------

    # Separator between status-bar fields.  Exposed as a class attribute
    # rather than inlined so subclasses that need to splice their own
    # sections into a formatted probe string (VisibilityScatter builds a
    # per-layer value section) can split on it without hard-coding the
    # literal in two places.
    _PROBE_SEP = " &nbsp;|&nbsp; "

    def _probe_envelope(self, status: str, label: str, **extra) -> dict:
        """Wrap a probe answer as ``{"label": ..., "probe": {...}}``.

        ``label`` is the HTML the status bar renders and remains the only
        key the browser reads — the ``CustomJS`` hover callback in
        ``_add_comm_hover`` does ``if (resp.label) info_div.text =
        resp.label`` — so ``"probe"`` is inert client-side.  It exists so
        Python callers and tests can assert on *structure* rather than on
        presentation markup.  Tests that matched on ``"empty"`` or on an
        em dash have twice broken purely because the label format
        changed, which is a bad reason for a test to fail.

        Parameters
        ----------
        status : str
            One of ``"ok"``, ``"out_of_range"``, ``"no_data"``,
            ``"error"``.  This is the fault-tolerance lever: a caller
            asking "was there data here" reads ``status`` and the
            per-value ``None``s, never the label.
        label : str
            The status-bar HTML, unchanged from what this method's
            callers produced before the envelope existed.
        **extra
            Merged into the ``"probe"`` dict.  Every numeric value must
            have gone through ``_json_num`` first — see its docstring for
            why a stray NaN breaks the entire p2j response and not just
            one field.
        """
        return {"label": label, "probe": {"status": status, **extra}}

    def _ensure_identity_tables(
        self, polarization: Optional[str] = None,
    ) -> "IdentityTables":
        """Fetch (once per selection+polarization) and cache the static
        identity tables used for local hover-probe matching -- see
        ``IdentityTables``'s docstring in ``data/reader.py``.

        Cache key is ``(selection, polarization)``. ``SelectionSpec``
        is a plain dataclass (not frozen, but still ``eq``-generating),
        so equality comparison is cheap and correct without needing an
        explicit "did selection change" signal from callers -- safe to
        call unconditionally on every render (see
        ``VisibilityRaster._render``,
        ``VisibilityScatter._render_all_layers``): the fetch only
        actually happens when the key changes, so a pan/zoom or a
        scaling change that leaves selection and polarization alone
        costs nothing here.
        """
        key = (self._selection, polarization)
        if self._identity_tables_key != key:
            self._identity_tables = self._backend.identity_tables(
                self._selection, polarization=polarization,
            )
            self._identity_tables_key = key
        return self._identity_tables

    def _match_identity(
        self,
        *,
        t_range: Optional[tuple[float, float]] = None,
        bl_range: Optional[tuple[float, float]] = None,
        bl_ids: Optional[list] = None,
        freq_range: Optional[tuple[float, float]] = None,
        polarization: Optional[str] = None,
    ) -> dict:
        """Resolve field/scan/antenna/spw identity from native-coordinate
        ranges against the cached ``IdentityTables`` -- pure lookup, no
        backend call.

        Ported from ``probe_raster_pixel``'s pre-2026-09 per-partition
        inline identity-gathering (``MSv2Backend``/``MSv4Backend``) --
        same comparisons, same edge-case handling (e.g. the
        nearest-channel fallback when an exact frequency-range match
        misses entirely), now run once against tables fetched once per
        selection instead of by re-scanning every partition on every
        hover. See ``IdentityTables``'s docstring in ``data/reader.py``
        for the full rationale, and ``VisibilityRaster``'s and
        ``VisibilityScatter``'s hover-probe implementations for how
        each derives the ``*_range`` arguments passed in here -- that
        derivation is the only part that differs between the two
        widgets; everything past it is identical.

        Any of ``t_range``/``bl_range``/``freq_range`` left ``None``
        skips that axis's contribution entirely -- exactly like the
        pre-redesign code's ``x_dim_name``/``y_dim_name`` guards, which
        only ever compared the axes actually present on the probed
        grid.

        ``bl_ids`` (hover-probe redesign piece 3, 2026-09): optional
        exact set of matched ``baseline_id`` values, alongside
        ``bl_range``. When given, antenna pairs are resolved by direct
        dict lookup against exactly these ids instead of a ``bl_range``
        scan -- see the note below for why that distinction matters.
        ``None`` (the default, and the only option pieces 1 and 2 have)
        falls back to the ``bl_range`` scan exactly as before.

        Why ``bl_range`` alone is not always enough
        ---------------------------------------------
        ``bl_range``'s scan matches every ``baseline_id`` *between* the
        given min and max against ``tables.baseline_antennas`` -- a
        contiguous-range test. That's a deliberate, acceptable
        approximation for pieces 1 (raster hover) and 2 (scatter's
        coarse grid), which only ever have a min/max to offer and are
        explicitly coarse by design. It is not acceptable for piece 3
        (scatter click-to-exact, ``VisibilityScatter._handle_probe_region``):
        an exact click whose matched baseline_ids happen to be
        non-contiguous (baseline_id has no structural relationship to
        the plot's actual x/y axes, unlike time or frequency, so gaps
        are the common case, not an edge case) would otherwise report
        antenna pairs that were never in the clicked rectangle -- wrong
        for a method whose whole purpose is being exact, and a real
        correctness risk for a future flag command built from that
        result. Piece 3 already has the discrete matched ids on hand at
        no extra cost (they come from the same reduced mask ``bl_range``
        itself is derived from -- see ``XArrayReader.probe_scatter_region``),
        so it passes them here instead of only the range.

        Returns
        -------
        dict with keys ``field_names``, ``scan_names``,
        ``antenna_pairs``, ``freq_range_ghz``, ``spw_channels``,
        ``spw_ids``, ``channel_width_hz`` -- the same shape
        ``probe_raster_pixel`` already returned, so ``_format_probe``
        and ``_flag_key`` need no changes to consume it.
        """
        tables = self._ensure_identity_tables(polarization)

        field_names: set = set()
        scan_names:  set = set()
        if t_range is not None:
            t0, t1 = min(t_range), max(t_range)
            for s in tables.scans:
                if s.t_end >= t0 and s.t_start <= t1:
                    field_names.add(s.field_name)
                    scan_names.add(s.scan_name)

        antenna_pairs: list = []
        if bl_ids is not None:
            # Exact path (piece 3): direct lookup, no range scan, no
            # false positives from a gap between matched ids -- see the
            # docstring note above.
            for bid in bl_ids:
                pair = tables.baseline_antennas.get(int(bid))
                if pair is not None and pair not in antenna_pairs:
                    antenna_pairs.append(pair)
        elif bl_range is not None:
            bl_lo, bl_hi = min(bl_range), max(bl_range)
            for bid, pair in tables.baseline_antennas.items():
                if bl_lo <= bid <= bl_hi and pair not in antenna_pairs:
                    antenna_pairs.append(pair)

        freq_range_ghz: Optional[tuple[float, float]] = None
        spw_channels: dict = {}
        spw_ids: list = []
        channel_width: Optional[float] = None
        if freq_range is not None:
            f_lo, f_hi = min(freq_range), max(freq_range)
            for spw in tables.spws:
                freqs = spw.frequencies
                if freqs.size == 0:
                    continue
                mask = (freqs >= f_lo) & (freqs <= f_hi)
                if not mask.any():
                    # Same nearest-channel fallback as the pre-redesign
                    # inline code: an exact range miss (e.g. the cell is
                    # narrower than one channel) would otherwise report
                    # this SPW as untouched even though the nearest
                    # channel is plainly the one under the cursor.
                    #
                    # Only for the SPW whose band holds the cell (2026-12-12,
                    # uvcoverage slice 3): applied to every SPW, it added
                    # the nearest channel of each OTHER window too -- a uv
                    # point at a window's mean frequency (between two
                    # channels) read as a range across all windows.
                    f_centre = (f_lo + f_hi) / 2.0
                    w = abs(float(spw.channel_width_hz or 0.0))
                    if freqs.size > 1 and not w:
                        w = float(np.median(np.abs(np.diff(np.sort(freqs)))))
                    if not (freqs.min() - w / 2 <= f_centre <= freqs.max() + w / 2):
                        continue
                    nearest  = freqs[np.argmin(np.abs(freqs - f_centre))]
                    mask = freqs == nearest
                if not mask.any():
                    continue
                f_sub = freqs[mask]
                lo_g, hi_g = float(f_sub.min()) / 1e9, float(f_sub.max()) / 1e9
                if freq_range_ghz is None:
                    freq_range_ghz = (lo_g, hi_g)
                else:
                    freq_range_ghz = (min(freq_range_ghz[0], lo_g),
                                       max(freq_range_ghz[1], hi_g))
                idx = np.flatnonzero(mask)
                lo_c, hi_c = int(idx.min()), int(idx.max())
                if channel_width is None:
                    channel_width = spw.channel_width_hz
                key = spw.spw_id
                if key in spw_channels:
                    prev = spw_channels[key]
                    spw_channels[key] = [min(prev[0], lo_c), max(prev[1], hi_c)]
                else:
                    spw_channels[key] = [lo_c, hi_c]
                spw_ids.append(key)

        return {
            "field_names":      sorted(field_names),
            "scan_names":       sorted(scan_names),
            "antenna_pairs":    antenna_pairs,
            "freq_range_ghz":   freq_range_ghz,
            "spw_channels":     spw_channels,
            "spw_ids":          sorted(set(spw_ids), key=str),
            "channel_width_hz": channel_width,
        }

    def _flag_key(self, info: dict) -> dict:
        """Everything needed to write this probe back as a flag.

        A ``FlagOperation`` has to address visibilities *in the original
        MS*, and a pixel on screen is not that: it is a Datashader cell
        over a concatenated, selection-filtered view.  This assembles the
        coordinate identity that survives the round trip.

        Fields, and why each is needed:

        ``spw_channels``
            ``{spw: [c_lo, c_hi]}``.  The key is whatever identity the
            store provides -- a numeric id where one exists, otherwise
            the spectral window *name*, which is all xarray-ms 0.5.6
            offers.  Only a numeric key can be pasted into CASA's
            ``spw='0:137~139'`` directly; a name needs a SPECTRAL_WINDOW
            lookup the backend cannot perform (see the handoff).  Read from each partition's own
            frequency coordinate, so it is exact rather than
            reconstructed from an average channel width.  A dict rather
            than one range because a cell can span concatenated SPWs.
        ``freq_range_ghz``
            The physical equivalent.  Survives a repartition or an SPW
            renumbering (``split``/``mstransform`` renumber; frequency
            does not), so ``FlagDB`` stores this and ``spw_channels`` is
            the convenience form.
        ``time_range``
            MJD seconds, from the cell bounds -- computed from *local*
            neighbour spacing, not a global average, so inter-scan gaps
            do not inflate it.
        ``antenna_pairs`` / ``field_names`` / ``scan_names``
            The remaining selection axes a flag command takes.
        ``correlation``
            The polarisation actually displayed; a raster shows one at a
            time and flagging the others would be wrong.

        Returns ``{}`` when the probe found nothing, so a caller can test
        truthiness rather than inspecting fields.
        """
        from .axes import Axis

        if info.get("value") is None and not info.get("spw_channels"):
            return {}

        # Time is whichever axis carries it; a raster can plot time on
        # either, and the cell bounds are per-axis.
        t_range = None
        if self._y_dim is Axis.TIME:
            t_range = info.get("y_range")
        elif self._x_dim is Axis.TIME:
            t_range = info.get("x_range")

        key = {
            "spw_channels":  info.get("spw_channels") or {},
            "freq_range_ghz": info.get("freq_range_ghz"),
            # Lets a consumer check the affine channel<->frequency
            # assumption instead of trusting it: channel index is only
            # linear in frequency when the width is uniform, and an
            # irregular or concatenated window breaks that silently.
            "channel_width_hz": info.get("channel_width_hz"),
            "time_range":    [float(t_range[0]), float(t_range[1])]
                             if t_range else None,
            "antenna_pairs": info.get("antenna_pairs") or [],
            "field_names":   info.get("field_names") or [],
            "scan_names":    info.get("scan_names") or [],
            "correlation":   getattr(self, "_polarization", None),
            "data_column":   getattr(self._selection, "data_column", None),
        }
        return key

    def _format_coord(self, value, info) -> str:
        """Render one axis coordinate for the status bar.

        The single place a coordinate becomes text, so the axis, the
        probe, and the export cannot disagree.  Three behaviours, in
        order:

        * **Time** goes through ``tick_format.format_tick`` — the same
          function the axis formatter and the matplotlib export use, so
          the probe reads ``6m 20s`` where the axis reads ``6m 20s``.
          It previously printed raw MJD seconds (``1.35331e+09``) beside
          an axis showing elapsed time.
        * **Dimensioned** values get an SI prefix: ``372.7640 GHz``, not
          ``3.72764e+11``.  ``si_scale`` is Python-only and needs no
          JS counterpart; see its docstring.
        * **Index and dimensionless** values print plainly.

        The label comes from *info*, so a substituted axis reports what
        was actually plotted rather than what was asked for.
        """
        from ..gridplot.tick_format import format_tick, si_scale
        from .axes import Axis

        label = info.label
        if info.axis is Axis.TIME:
            # Where the axis counts elapsed time from: a raster's first
            # cell centre (its range starts half a cell earlier), else
            # the low end of the range.
            if info is self._y_info:
                origin = getattr(self, "_y_origin", None)
                origin = self._y_range[0] if origin is None else origin
            else:
                origin = getattr(self, "_x_origin", None)
                origin = self._x_range[0] if origin is None else origin
            if self._time_labels == "utc":
                from ..gridplot.tick_format import utc_datetime_text
                try:
                    return f"<b>{label}:</b> {utc_datetime_text(float(value))} UTC"
                except (OverflowError, ValueError, OSError):
                    pass
            return f"<b>{label}:</b> {format_tick(float(value), True, origin)}"
        scaled, unit = si_scale(float(value), info.unit)
        text = f"{scaled:.6g}" if not unit else f"{scaled:.6g} {unit}"
        return f"<b>{label}:</b> {text}"

    def _format_probe(self, info: dict, quantity_label: str = "") -> str:
        """Format a probe result dict as an HTML status-bar string."""
        parts: list[str] = []

        val = info.get("value")
        lbl = quantity_label or "Value"
        if val is not None:
            parts.append(f"<b>{lbl}:</b> {val:.6g}")
        else:
            parts.append(f"<b>{lbl}:</b> <i>empty</i>")

        xc = info.get("x_centre")
        yc = info.get("y_centre")
        if xc is not None:
            parts.append(self._format_coord(xc, self._x_info))
        if yc is not None:
            parts.append(self._format_coord(yc, self._y_info))

        # Only when neither axis already reports frequency -- on a
        # time-vs-baseline raster the cell's frequency span is genuinely
        # extra information, but beside a Frequency axis it was printing
        # the same number twice under two names.
        from .axes import Axis
        shows_freq = any(i.axis is Axis.FREQUENCY
                         for i in (self._x_info, self._y_info))
        fg = info.get("freq_range_ghz")
        if fg is not None and not shows_freq:
            lo, hi = float(fg[0]), float(fg[1])
            # 6 significant figures cannot resolve one channel width
            # (~15.6 MHz on a 372 GHz centre is the 7th digit), so a real
            # range rendered as "372.764-372.764".  Widen, and collapse to
            # a single value when the ends are genuinely equal.
            if lo == hi:
                parts.append(f"<b>Freq:</b> {lo:.9g} GHz")
            else:
                parts.append(f"<b>Freq:</b> {lo:.9g}\u2013{hi:.9g} GHz")

        for field in (info.get("field_names") or []):
            parts.append(f"<b>Field:</b> {field}")
            break

        scans = info.get("scan_names") or []
        if scans:
            # Sorted, ranges, at most five pieces (2026-11-18): see
            # selection_text.format_scan_list.
            from .selection_text import format_scan_list
            parts.append(f"<b>Scan:</b> {format_scan_list(scans)}")

        pairs = info.get("antenna_pairs") or []
        if pairs:
            bl_str = "; ".join(f"{a}&{b}" for a, b in pairs[:3])
            if len(pairs) > 3:
                bl_str += f" (+{len(pairs)-3})"
            parts.append(f"<b>BL:</b> {bl_str}")
        bl_len = info.get("baseline_length_m")
        if bl_len is not None:
            from ..gridplot.raster_grid import format_length
            parts.append(f"<b>Length:</b> {format_length(bl_len)}")

        n = info.get("n_scatter_samples")
        if n is not None:
            parts.append(f"<b>N:</b> {n}")

        return self._PROBE_SEP.join(parts)
