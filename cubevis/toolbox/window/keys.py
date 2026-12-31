"""The keyboard frame an application's keys run in (M0b4, 2026-12-16;
moved from visplot's ``_HOTKEYS_JS``).

What is the window's: keys act only while the pointer is over the
application (in a notebook, where it shares the page) or always when it
owns the window; never while typing (inputs, selects, the tables' cells)
or with Ctrl / Cmd / Alt held; ``?`` with nothing under the pointer shows
the key sheet (``?`` over a control is the help key, help_text.py, which
runs first); Esc closes the drawer unless it is pinned.  What is the
application's: which keys do what -- ``cases``, the body of a JavaScript
``switch (e.key)`` that sets ``done = true`` when it acted, with any
helpers it needs in ``helpers``.

In ``cases`` and ``helpers``: ``e`` (the event), ``press(button)`` (runs
a button's own click callbacks; false if it is missing or disabled),
``dr`` (this window's drawers, ``window.__cvDrawerFor[uid]``, or
undefined) and ``st`` (their state).

The script's args: ``uid``, ``owns_window``, ``keys`` (the sheet's
``[key, what it does]`` rows), plus whatever the application's code uses.
"""

import html as _html

__all__ = ["keys_js"]

_HEAD = "\nwindow.__cvKeys = window.__cvKeys || {};\nif (!window.__cvKeys[uid]) {\n    window.__cvKeys[uid] = true;\n    let inside = owns_window;\n    const isOurs = (e) => {\n        const path = e.composedPath ? e.composedPath() : [e.target];\n        return path.some(el => el && el.classList && el.classList.contains('cv-root-' + uid));\n    };\n    if (!owns_window) {\n        document.addEventListener('mouseover', (e) => { inside = isOurs(e); }, true);\n    }\n    const typing = (e) => {\n        const path = e.composedPath ? e.composedPath() : [e.target];\n        for (const el of path) {\n            if (!el || !el.tagName) continue;\n            const t = el.tagName;\n            if (t === 'INPUT' || t === 'TEXTAREA' || t === 'SELECT' || el.isContentEditable) return true;\n            if (el.classList && (el.classList.contains('slick-cell') || el.classList.contains('slick-viewport'))) return true;\n        }\n        return false;\n    };\n    const press = (b) => {\n        if (!b || b.disabled) return false;\n        for (const cb of (b.js_event_callbacks['button_click'] || [])) cb.execute(b);\n        return true;\n    };\n"

_SHEET = '    const sheetId = \'__cv_key_sheet\';\n    const hideSheet = () => { const el = document.getElementById(sheetId); if (el) el.remove(); };\n    const showSheet = () => {\n        if (document.getElementById(sheetId)) { hideSheet(); return; }\n        const o = document.createElement(\'div\');\n        o.id = sheetId;\n        o.style.cssText = \'position:fixed;inset:0;z-index:2147482500;display:flex;align-items:center;\' +\n            \'justify-content:center;background:rgba(17,17,27,0.55);font:13px system-ui,sans-serif\';\n        const box = document.createElement(\'div\');\n        box.style.cssText = \'background:#1e1e2e;color:#cdd6f4;border:1px solid #45475a;border-radius:10px;\' +\n            \'padding:14px 20px;box-shadow:0 10px 30px rgba(0,0,0,0.45);min-width:26rem\';\n        let h = \'<div style="font-size:15px;font-weight:600;margin-bottom:8px">@TITLE@</div><table>\';\n        for (const [k, what] of keys)\n            h += \'<tr><td style="padding:2px 14px 2px 0;white-space:nowrap;font-family:monospace;color:#f9e2af">\' +\n                 k + \'</td><td>\' + what + \'</td></tr>\';\n        h += \'</table><div style="margin-top:8px;color:#a6adc8;font-size:11px">Any key or click closes this.</div>\';\n        box.innerHTML = h;\n        o.appendChild(box);\n        o.addEventListener(\'click\', hideSheet);\n        document.body.appendChild(o);\n    };\n    document.addEventListener(\'keydown\', (e) => {\n        if (document.getElementById(sheetId)) { hideSheet(); e.preventDefault(); return; }\n        if (e.ctrlKey || e.metaKey || e.altKey) return;\n        if (!inside || typing(e)) return;\n        // \'?\' with a control\'s help under the pointer was handled by the\n        // help key (help_text.py), which runs first and prevents default.\n        if (e.key === \'?\') { setTimeout(() => { if (!e.defaultPrevented) showSheet(); }, 0); return; }\n        if (e.defaultPrevented || e.repeat && e.key === \'Enter\') return;\n        let done = false;\n        const dr = (window.__cvDrawerFor || {})[uid];\n        const st = dr ? dr.state : {};\n        switch (e.key) {\n'

_TAIL = "        case 'Escape':\n            if (dr && st.open && !st.pinned) { dr.open(null); done = true; }\n            break;\n        }\n        if (done) { e.preventDefault(); e.stopPropagation(); }\n    }, true);\n}\n"


def keys_js(cases, *, helpers="", title="keys"):
    """The init script for an application's keys: the frame above around
    its ``cases`` (and ``helpers``); ``title`` heads the key sheet.
    Leading newlines of ``cases`` and ``helpers`` are dropped, so each
    can be a triple-quoted string that starts on its own line."""
    cases, helpers = cases.lstrip("\n"), helpers.lstrip("\n")
    return _HEAD + helpers + _SHEET.replace("@TITLE@", _html.escape(title)) + cases + _TAIL
