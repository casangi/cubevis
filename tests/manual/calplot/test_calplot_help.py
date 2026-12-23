"""test_calplot_help.py -- calplot's status-area help and its documentation.

calplot's controls describe themselves in the status area while the
pointer is over them (``cubevis/toolbox/calplot/help_text.py``, the
machinery shared with visplot in ``toolbox/window``).  Each text names its
long form by a ``cp-`` label; **?** opens ``<docs>/help/<label>.html``, a
page the documentation build writes for every ``cp-`` label
(docs/source/extensions/vp_help.py), forwarding to
``applications/calplot_help.html#<label>``.  A label used in the code but
not defined in the documentation would send the reader to the index
instead of the entry, silently.  So:

* every ``cp-`` label in the calplot code is defined in ``docs/source``,
  and none twice;
* calplot's index label opens its page at the top (the first line of
  ``calplot_help.md``);
* a text without a label fits the status area (``TRACKING_BUDGET``), and
  none writes the cue into the text (the ⓘ is drawn in the browser);
* every help is wired to a control in ``cal_plotter.py``, and nothing is
  wired to a help that does not exist;
* ``cubevis.docs('calplot')`` names the starting page, which exists.

Read from the sources, without building the documentation.  The build
itself was checked on 2026-12-18 (Sphinx 8, furo): help/cp-*.html for
the 15 labels, each landing on its entry in headless Chrome.  Labels are
append-only within a major.minor, as visplot's are.

Run:  python -m pytest test_calplot_help.py -q
"""
from __future__ import annotations

import os
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))

from cubevis.toolbox.calplot import help_text as cht   # noqa: E402
from cubevis.toolbox.window import help_text as wht    # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
CODE = ROOT / "cubevis" / "toolbox" / "calplot"
DOCS = ROOT / "docs" / "source"
HELP_PAGE = DOCS / "applications" / "calplot_help.md"
START_PAGE = DOCS / "applications" / "calplot_starting.md"

_MD_TARGET = re.compile(r"^\((cp-[a-z0-9-]+)\)=\s*$", re.M)
_RST_TARGET = re.compile(r"^\.\. _(cp-[a-z0-9-]+):\s*$", re.M)
_CODE_LABEL = re.compile(r"""["'](cp-[a-z0-9-]+)["']""")
_FENCE = re.compile(r"^(```|~~~).*?^\1\s*$", re.M | re.S)
_REF = re.compile(r"\{ref\}`(cp-[a-z0-9-]+)`")


def doc_labels() -> list:
    out = []
    for p in sorted(DOCS.rglob("*")):
        if p.suffix == ".md":
            out += _MD_TARGET.findall(_FENCE.sub("", p.read_text(encoding="utf-8")))
        elif p.suffix == ".rst":
            out += _RST_TARGET.findall(p.read_text(encoding="utf-8"))
    return out


def code_labels() -> set:
    found = set()
    for p in CODE.glob("*.py"):
        found |= set(_CODE_LABEL.findall(p.read_text(encoding="utf-8")))
    found |= {label for _t, label in cht.HELP.values() if label}
    found |= {cht.INDEX, cht.STATUS_LABEL}
    return found


def test_prefix_and_index():
    assert wht.PREFIXES["calplot"] == "cp-"
    assert cht.INDEX == wht.INDEX_LABELS["calplot"] == "cp-help"


def test_every_code_label_is_documented():
    missing = sorted(code_labels() - set(doc_labels()))
    assert not missing, f"not defined in docs/source: {missing}"


def test_no_label_defined_twice():
    twice = [k for k, n in Counter(doc_labels()).items() if n > 1]
    assert not twice, twice


def test_index_label_is_the_top_of_the_page():
    first = HELP_PAGE.read_text(encoding="utf-8").lstrip().splitlines()[0]
    assert first == f"({cht.INDEX})="


def test_references_resolve():
    """{ref} links in calplot's pages name labels that exist."""
    defined = set(doc_labels())
    for page in (HELP_PAGE, START_PAGE):
        bad = set(_REF.findall(page.read_text(encoding="utf-8"))) - defined
        assert not bad, (page.name, sorted(bad))


@pytest.mark.parametrize("name", sorted(cht.HELP))
def test_unlabelled_text_fits(name):
    tracking, label = wht.split_spec(cht.HELP[name])
    if label:
        assert label.startswith("cp-"), name
        return
    n = len(wht.visible_text(tracking))
    assert n <= wht.TRACKING_BUDGET, f"{name}: {n} characters"


@pytest.mark.parametrize("name", sorted(cht.HELP))
def test_no_cue_written_into_the_text(name):
    tracking, _label = wht.split_spec(cht.HELP[name])
    assert "for more" not in tracking and "press <b>h</b>" not in tracking, name


def test_every_help_is_wired_and_nothing_else():
    # the window's own (helped), and the flag controls' (hover: the same
    # function, passed to CalFlagController.build_widgets)
    src = (CODE / "cal_plotter.py").read_text(encoding="utf-8") + "\n" + \
        (CODE / "flag_controls.py").read_text(encoding="utf-8")
    wired = set()
    for m in re.finditer(r"\b(?:helped|hover)\(", src):   # the name closing each call
        depth, i = 1, m.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(src[i], 0)
            i += 1
        name = re.search(r"""["'](\w+)["']\s*\)$""", src[m.end():i])
        if name:
            wired.add(name.group(1))
    assert wired == set(cht.HELP), (sorted(set(cht.HELP) - wired), sorted(wired - set(cht.HELP)))


def test_status_marker():
    m = cht.status_marker()
    assert wht.visible_text(m) == "" and wht.label_in("x" + m) == "cp-status"


def test_docs_page_name():
    from cubevis import _docs
    assert _docs.PAGES["calplot"] == "applications/calplot_starting.html"
    assert START_PAGE.exists()
    index = (DOCS / "index.md").read_text(encoding="utf-8")
    assert "applications/calplot_starting" in index and "applications/calplot_help" in index
