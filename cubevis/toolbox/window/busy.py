"""busy.py -- the busy indicator: window.__cvSetBusy(on).

While a request to Python is outstanding, a transparent layer over the
application's Bokeh roots shows the progress cursor and a "Working…" chip
(Bokeh's widgets and canvases declare cursors of their own, so a cursor
set on the page does not show over them; see visplot's doPlot notes).
Reference counted: ``__cvSetBusy(true)`` per request, ``__cvSetBusy(false)``
per reply; a watchdog gives up only when no reply can still come.

Written for visplot (2026-09, ``visibility_plot._CV_SET_BUSY_JS``, which
names it still); moved here unchanged for calplot (2026-12-20), which
loads it at page load and calls it around each request to Python.  Notes
from its first home follow.

Shared, idempotent busy-cursor overlay -- the CORE piece of what was
previously a single, plotter-only `cvSetBusy()` (see visibility_
plotter.py's own doPlot() script, which now delegates its overlay work
to this same function via `window.__cvSetBusy`, wrapping it with its
own plot_btn/reload_btn disabling). Exposed here, on `window`, so
_add_rerender_trigger()'s OWN independent CustomJS (below) -- which
fires on ordinary pan/zoom, not just a Plot press -- can show the
exact same busy indicator during a re-render round trip (2026-09, on
request: a pan/zoom re-render with no busy indicator at all was very
plausibly what looked like "cursor tracking has frozen" in earlier
testing -- hovering during the ~300ms-debounced round trip a pan/zoom
triggers found nothing wrong, just nothing visibly indicating a
request was in flight).

Embedded verbatim into MULTIPLE independently-triggered CustomJS
scripts (this one included) rather than defined once and referenced,
because there is no reliable guarantee about which one runs first --
a user can pan/zoom a freshly-built panel before ever pressing Plot,
and `window.__cvSetBusy` must already exist when that happens. The
`window.X = window.X || function(){...}` idiom makes every copy a
no-op after the first one runs, matching this app's existing pattern
for other cross-script shared helpers (see __cvInstallSelectViewGuard).
Takes no button references (unlike the original) -- purely the
cursor/overlay, since the overlay already covers this app's one Bokeh
root (toolbar included), and callers that also want specific buttons
disabled (only doPlot() does) do that themselves around the call.
"""

#: CustomJS / init-script code defining ``window.__cvSetBusy`` (idempotent)
BUSY_JS = """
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
        // Written only when the place changes (2026-12-21).  The comparison
        // was with el.style.cssText, which the browser gives back
        // normalised ("left: 0px; ..."), never equal to what was written:
        // the style, cursor included, was rewritten every 200 ms, and on
        // macOS the spinner came and went over the drawers while busy.
        if (el.__cvCss !== css) { el.style.cssText = css; el.__cvCss = css; }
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
