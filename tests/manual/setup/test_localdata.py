"""This computer's CASA data (notes section 85): what ``status`` shows and
when ``update-data`` may update it, with the real casaconfig."""
import importlib.util
import os

import pytest

from cubevis.setup import capabilities as C
from cubevis.setup import localdata as LD

pytestmark = pytest.mark.skipif(importlib.util.find_spec("casaconfig") is None,
                                reason="casaconfig")


def _home(tmp_path, monkeypatch, measurespath):
    home = tmp_path / "home"
    (home / ".casa").mkdir(parents=True)
    (home / ".casa" / "config.py").write_text(f"measurespath = {str(measurespath)!r}\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CASASITECONFIG", raising=False)
    return home


def test_missing_data_can_be_downloaded(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch, tmp_path / "home" / "casadata")
    rep = LD.report()
    assert rep["casaconfig"] and rep["measurespath"] == str(home / "casadata")
    assert rep["updatable"] and rep["missing"]
    assert LD.describe(rep, str(home)).startswith("~/casadata: no data yet")


def test_casaconfigs_own_data_is_updatable_and_others_are_not(tmp_path, monkeypatch):
    d = tmp_path / "data"
    (d / "geodetic").mkdir(parents=True)
    _home(tmp_path, monkeypatch, d)
    rep = LD.report()
    assert not rep.get("updatable") and "casaconfig does not maintain it" in rep["why"]
    assert "not updated by setup: casaconfig does not maintain it" in LD.describe(rep)


def test_no_casaconfig_is_said():
    assert LD.describe({"casaconfig": False}) == "none here (no casaconfig in this Python)"
    assert C.describe_versions(None) == ""
