"""visplot's whole page as JSON, made the same way on every run.

For moves of code that must not change the page (the shared window code,
M0 in ``devel/notes/drs/calplot/calplot_c1_proposal.md`` section 10): run
it before and after, then compare the two files.  Equal files mean the
same Bokeh models with the same properties, CSS and JavaScript.

    python devel/tools/window/page_json.py MS OUT.json [--layout grid]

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
import sys
import uuid

_rng = random.Random(55)
uuid.uuid4 = lambda: uuid.UUID(int=_rng.getrandbits(128), version=4)


def page_json(ms: str, layout: str | None = None) -> dict:
    from bokeh.document import Document
    from cubevis.toolbox.visplot import VisibilityPlotter

    kw = {"prefs": False}
    if layout:
        kw["layout"] = layout
    vp = VisibilityPlotter(ms=ms, **kw)
    try:
        root = vp._build_layout()
        doc = Document()
        doc.add_root(root)
        ser = doc.to_json()
        content = getattr(ser, "content", ser)
        return content
    finally:
        vp.close()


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
    a = ap.parse_args(argv)
    data = page_json(a.ms, a.layout)
    with open(a.out, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True, default=_encode)
    print(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
