"""``setup HOST --devel``: the wheel of this checkout (``cubevis.setup.devel``).

    pytest tests/manual/setup/test_devel.py

Its trip to the node and the development environment are in
``test_envmake.py`` (the node program) and ``test_cli.py`` (the rig).
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from cubevis.setup import devel as D
from cubevis.setup import state as S
from cubevis.setup.steps import Ctx
from cubevis.setup.ui import UI


def _wheel(path: Path, version="1.1.9.dev3+gabc", fp="k2-0123456789abcdef0123") -> Path:
    w = path / f"cubevis-{version}-py3-none-any.whl"
    meta = (f"Metadata-Version: 2.1\nName: cubevis\nVersion: {version}\n"
            "Description-Content-Type: text/markdown\n\n# cubevis\n\ntext\n"
            + (f"\n<!-- cubevis-kernel-fingerprint: {fp} -->\n" if fp else ""))
    with zipfile.ZipFile(w, "w") as z:
        z.writestr(f"cubevis-{version}.dist-info/METADATA", meta)
        z.writestr("cubevis/__init__.py", "")
    return w


def test_a_wheels_version_and_stamped_fingerprint(tmp_path):
    assert D.info(_wheel(tmp_path)) == {"version": "1.1.9.dev3+gabc",
                                        "fingerprint": "k2-0123456789abcdef0123"}
    other = tmp_path / "o"
    other.mkdir()
    assert D.info(_wheel(other, fp=None))["fingerprint"] is None


def test_built_with_pdm_when_there_is_one_else_pip(monkeypatch, tmp_path):
    monkeypatch.setattr(D.shutil, "which", lambda n: "/opt/bin/pdm" if n == "pdm" else None)
    assert D.build_command(Path("/src"), tmp_path) == ["/opt/bin/pdm", "build", "--no-sdist",
                                                       "-d", str(tmp_path)]
    monkeypatch.setattr(D.shutil, "which", lambda n: None)
    cmd = D.build_command(Path("/src"), tmp_path)
    assert cmd[1:] == ["-m", "pip", "wheel", "--no-deps", "-w", str(tmp_path), "/src"]


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("CUBEVIS_HOST_ID", "gui1")
    return Ctx(UI(yes=True, out=io.StringIO(), inp=io.StringIO()), S.load())


def test_the_wheel_is_built_once_and_must_have_this_computers_code(ctx, tmp_path, monkeypatch):
    built = []

    def fake_build(root, ui=None):
        d = tmp_path / f"b{len(built)}"
        d.mkdir()
        built.append(root)
        return _wheel(d)

    monkeypatch.setattr(D, "build", fake_build)
    got = D.local_wheel(ctx, "k2-0123456789abcdef0123")
    assert got["version"] == "1.1.9.dev3+gabc" and got["path"].exists() and len(built) == 1
    assert D.local_wheel(ctx, "k2-0123456789abcdef0123") is got and len(built) == 1
    # Another code than here (cubevis imported from elsewhere): refused, not sent.
    del ctx._devel_wheel
    with pytest.raises(D.DevelError, match="kernel-side code k2-0123456789abcdef0123, but cubevis here"):
        D.local_wheel(ctx, "k2-ffffffffffffffffffff")


def test_devel_needs_a_checkout(ctx, monkeypatch):
    monkeypatch.setattr(D.checkout, "checkout_root", lambda: None)
    with pytest.raises(D.DevelError, match="needs cubevis imported from a checkout"):
        D.local_wheel(ctx, "k2-x")


@pytest.mark.skipif(not D.checkout.checkout_root(), reason="not run from a checkout")
def test_a_real_build_of_this_checkout_carries_its_fingerprint():
    """The build hook (``pdm_build.py``) stamps the wheel: what setup checks."""
    from cubevis import _fingerprint
    try:
        w = D.build(D.checkout.checkout_root())
    except D.DevelError as exc:                    # no network for the build backend, say
        pytest.skip(str(exc))
    try:
        assert D.info(w)["fingerprint"] == _fingerprint.fingerprint()
    finally:
        D.cleanup(w)
