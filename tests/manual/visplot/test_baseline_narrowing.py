"""The Baseline table lists only the baselines the Antenna ticks select
(2026-12-30): ``baseline_rows_for`` and its browser twin
``NARROW_BASELINES_JS`` (run with node), the line under the table, and the
plotter's wiring.  No CASA."""
from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from cubevis.toolbox.visplot import antenna_baseline_select as abs_

ANTS = ["DV03", "DA41", "DV01", "DA42"]
PAIRS = list(itertools.combinations(ANTS, 2))
BL = dict(ant1=[a for a, _ in PAIRS], ant2=[b for _, b in PAIRS],
          name=[f"{a}&{b}" for a, b in PAIRS], ident=[str(i) for i in range(len(PAIRS))])
# rows: 0 DV03&DA41, 1 DV03&DV01, 2 DV03&DA42, 3 DA41&DV01, 4 DA41&DA42, 5 DV01&DA42


def test_python_rule():
    f = abs_.baseline_rows_for
    assert f([], False, BL, 4) is None and f(None, True, BL, 4) is None
    assert f(ANTS, False, BL, 4) is None                 # all ticked = all
    assert f(["DA41"], False, BL, 4) == [0, 3, 4]
    assert f(["DA41"], True, BL, 4) == []                # both ends, one antenna: none
    assert f(["DA41", "DV01"], True, BL, 4) == [3]
    assert f(["DA41", "DV01"], False, BL, 4) == [0, 1, 3, 4, 5]
    t = abs_.baseline_note_text(3, 6, ["DA41"], False)
    assert "3 of 6 baselines" in t and "with DA41" in t
    assert "between" in abs_.baseline_note_text(1, 6, ["DA41", "DV01"], True)
    assert "6 baselines. None ticked" in abs_.baseline_note_text(None, 6, [], False)


def _run(ant_rows, both, show_all, bl_sel, why, filt=None):
    js = """
const ant_src = {data: {name: %s}, selected: {indices: %s}};
const bl_src = {data: %s, selected: {indices: %s}};
const mode = {active: %d};
const show_all = {active: %s};
const bl_filter = {indices: %s};
const note = {text: ''};
const why = %s;
%s
console.log(JSON.stringify({filter: bl_filter.indices, sel: bl_src.selected.indices,
                            note: note.text}));
""" % (json.dumps(ANTS), json.dumps(ant_rows), json.dumps(BL), json.dumps(bl_sel),
       1 if both else 0, "true" if show_all else "false",
       json.dumps(filt if filt is not None else list(range(6))), json.dumps(why),
       abs_.NARROW_BASELINES_JS)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "h.js"
        p.write_text(js)
        r = subprocess.run(["node", str(p)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.mark.parametrize("ant_rows,both", [([], False), ([1], False), ([1], True),
                                           ([1, 2], True), ([1, 2], False),
                                           ([0, 1, 2, 3], False)])
def test_js_matches_python(ant_rows, both):
    out = _run(ant_rows, both, False, [], "ant")
    want = abs_.baseline_rows_for([ANTS[i] for i in ant_rows], both, BL, 4)
    assert out["filter"] == (list(range(6)) if want is None else want)


def test_ticked_baselines_outside_are_unticked_and_show_all():
    # DA41 ticked; DA42&DV01 (row 5) was ticked: no longer listed, unticked
    out = _run([1], False, False, [4, 5], "ant")
    assert out["filter"] == [0, 3, 4] and out["sel"] == [4]
    assert "3 of 6 baselines are those with DA41" in out["note"]
    # Show all: every row listed; ticks kept (why='show' never unticks)
    out = _run([1], False, True, [4, 5], "show", filt=[0, 3, 4])
    assert out["filter"] == list(range(6)) and out["sel"] == [4, 5]
    assert "6 baselines shown (all)" in out["note"]


def test_the_plotter_wires_it():
    """The table has the view; Show all and the note are in the drawer."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
    src = Path(abs_.__file__).with_name("visibility_plotter.py").read_text()
    assert "view            = CDSView(filter=self._baseline_filter)" in src
    assert "NARROW_BASELINES_JS" in src and "self._baseline_show_all," in src
