"""
test_bridge_claim.py
====================
A comm for each page CommMgr (2026-12-03, spin-off issue 2 / review JC-1).

JupyterLab restoring a notebook together with an Output View of the visplot
cell renders the bridge widget once but the GUI twice.  Both GUI copies took
the bridge's one comm from ``window["cubevis_"+id]``; ``comm.onMsg`` holds
one handler, so the copy that set it first got no replies (both said
'running').  The bridge's slot now has ``claim()``: the first claim takes the
bridge's comm, later claims open a comm of their own on the same kernel
connection; ``CommsTransport.retrieveComm`` (cubevisjs) claims, falling back
to ``comm`` for an older bridge.  Colab's path has no second comm to open and
hands out its one comm, as before.

The bridge's JavaScript runs here under node with a fake kernel; the harness
check is ``devel/tools/jupyterlab_headless/examples/output_view.py``.
"""
from __future__ import annotations

import inspect
import json
import pathlib
import shutil
import subprocess
import textwrap

import pytest

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _bridge_js() -> str:
    from cubevis.bokeh.transport._low_level_transport import CommsTransport
    src = inspect.getsource(CommsTransport._display_bridge)
    start = src.index("function attachComm(")
    end = src.index("// ── Path 2: Google Colab")
    js = src[start:end]
    assert '"""' not in js
    return js


def _run(body: str) -> dict:
    js = textwrap.dedent("""
        globalThis.window = globalThis;
        const isDebug = false, el = {};
        const targetId = 'cm1';
        const opened = [];
        const kernel = {createComm: (t) => { const c = {target: t, n: opened.length + 1, openedWith: null,
                                                         open(d) { this.openedWith = d; }};
                                             opened.push(c); return c; }};
        const model = {widget_manager: {kernel}};
        %(bridge)s
        %(body)s
    """) % {"bridge": _bridge_js(), "body": body}
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@needs_node
def test_first_claim_takes_the_bridges_comm_later_ones_their_own():
    r = _run("""
        tryJupyterPath();
        const slot = window['cubevis_cm1'];
        const a = slot.claim(), b = slot.claim(), c = slot.claim();
        process.stdout.write(JSON.stringify({
            opened: opened.length, a: a.n, b: b.n, c: c.n, slotComm: slot.comm.n,
            target: [a.target, b.target, c.target], open: b.openedWith, onMsg: b.onMsg}));
    """)
    assert r["opened"] == 3                         # the bridge's + two claimed
    assert (r["a"], r["b"], r["c"]) == (1, 2, 3)
    assert r["slotComm"] == 1                       # `comm` unchanged, for older bundles
    assert r["target"] == ["cm1"] * 3
    assert r["open"] == {"status": "connected"} and r["onMsg"] is None


@needs_node
def test_a_new_bridge_render_starts_unclaimed():
    # A view opened later renders the bridge again: its comm goes to the GUI
    # copy rendered with it (as before this change).
    r = _run("""
        tryJupyterPath();
        const first = window['cubevis_cm1'].claim();
        tryJupyterPath();
        const second = window['cubevis_cm1'].claim();
        process.stdout.write(JSON.stringify({first: first.n, second: second.n, opened: opened.length}));
    """)
    assert r == {"first": 1, "second": 2, "opened": 2}


@needs_node
def test_colab_hands_out_its_one_comm():
    r = _run("""
        const comm = {n: 'colab'};
        attachComm(comm);
        const slot = window['cubevis_cm1'];
        process.stdout.write(JSON.stringify({a: slot.claim().n, b: slot.claim().n, opened: opened.length}));
    """)
    assert r == {"a": "colab", "b": "colab", "opened": 0}


def test_the_page_claims_its_comm():
    ts = (pathlib.Path(__file__).resolve().parents[3] / "cubevisjs" / "src" / "bokeh" / "transport"
          / "low_level_transport.ts").read_text()
    body = ts[ts.index("private async retrieveComm()"):ts.index("const isColab =")]
    assert 'typeof slot.claim === "function" ? slot.claim() : slot.comm' in body
    assert body.count("take()") == 2                # first look and the wait loop
    assert 'window["cubevis_" + target_id]?.comm' not in body
