"""visplot's whole page as JSON, made the same way on every run.

For moves of code that must not change the page (the shared window code,
M0 in ``devel/notes/drs/calplot/calplot_c1_proposal.md`` section 10): run
it before and after, then compare the two files.  Equal files mean the
same Bokeh models with the same properties, CSS and JavaScript, and the
same page scripts (the app context's init scripts, with their arguments).

    python devel/tools/window/page_json.py MS OUT.json [--layout grid]
        [--prefs '{"app": {"sidebar_open": true, "theme": "light"}}'] [--canonical]

With ``--canonical``, each model id is renamed by where it first appears
in the page's structure (``m1``, ``m2``, ...), so a move that only creates
the same models in another order still compares equal.  Use it once code
that builds models moves (M0b on); without it, the file shows Bokeh's own
ids, numbered in creation order.

Ids are made repeatable: Bokeh numbers its models in order (simple ids),
and ``uuid.uuid4`` is replaced by a seeded generator before cubevis is
imported, so the ids visplot draws from it repeat too.  Preferences are
the built-in defaults (``prefs=False``), so a user file cannot differ
between runs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import uuid

_rng = random.Random(55)
uuid.uuid4 = lambda: uuid.UUID(int=_rng.getrandbits(128), version=4)


def page_json(ms: str, layout: str | None = None, prefs: dict | None = None) -> dict:
    from bokeh.document import Document
    from cubevis.toolbox.visplot import VisibilityPlotter

    kw = {"prefs": prefs if prefs is not None else False}
    if layout:
        kw["layout"] = layout
    vp = VisibilityPlotter(ms=ms, **kw)
    try:
        root = vp._build_layout()
        doc = Document()
        doc.add_root(root)
        # The app context: its init scripts (the page scripts and their
        # arguments, added with add_init_script) are not in the layout.
        ctx = getattr(vp, "_app_context", None)
        if ctx is not None:
            doc.add_root(ctx)
        ser = doc.to_json()
        content = getattr(ser, "content", ser)
        return content
    finally:
        vp.close()


_ID = re.compile(r'"(?:id|buffer)": "(p\d+)"')


def canonical_ids(text: str) -> str:
    """Rename Bokeh's ids (``p1234``) by order of first appearance as an
    ``"id"`` in the sorted JSON, everywhere they occur."""
    names = {}
    for m in _ID.finditer(text):
        names.setdefault(m.group(1), f"m{len(names) + 1}")
    if not names:
        return text
    pat = re.compile(r'"(p\d+)"')
    return pat.sub(lambda m: f'"{names.get(m.group(1), m.group(1))}"', text)


def _encode(obj):
    """Bokeh's binary buffers as their id and a hash of their bytes (their
    repr carries a memory address, which differs on every run)."""
    data = getattr(obj, "data", None)
    if data is not None and hasattr(obj, "id"):
        return {"buffer": str(obj.id),
                "sha256": hashlib.sha256(bytes(data)).hexdigest()}
    return repr(obj)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("ms")
    ap.add_argument("out")
    ap.add_argument("--layout", default=None)
    ap.add_argument("--prefs", default=None,
                    help='preferences as JSON, e.g. \'{"app": {"sidebar_open": true}}\' '
                         '(layered over the user file; default: built-in only)')
    ap.add_argument("--canonical", action="store_true",
                    help="rename model ids by where they first appear")
    a = ap.parse_args(argv)
    prefs = None
    if a.prefs:
        prefs = {"format": "cubevis.visplot.prefs", "schema": 1, **json.loads(a.prefs)}
    data = page_json(a.ms, a.layout, prefs)
    text = json.dumps(data, indent=1, sort_keys=True, default=_encode)
    # The comm manager's port is chosen at random on every run.
    text = re.sub(r'("address": \[\s*"[^"]*",\s*)\d+', r"\g<1>0", text)
    if a.canonical:
        text = canonical_ids(text)
    with open(a.out, "w") as f:
        f.write(text)
    print(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
