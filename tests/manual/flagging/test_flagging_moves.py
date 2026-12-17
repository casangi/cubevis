"""M0c (2026-12-16): the flagging parts shared by visplot and calplot,
moved to ``cubevis.toolbox.flagging``.

Checks that the shared objects import nothing of either application and
work with a delta type that is not visplot's (a stand-in for calplot's,
which addresses solutions), and that visplot's names still work.
"""

import dataclasses
import subprocess
import sys
import uuid

import pytest


# A delta of another application: just what flagging.db needs.
@dataclasses.dataclass(frozen=True)
class SolutionDelta:
    antenna: str
    flag: bool = True
    seq: int = 0
    delta_id: str = dataclasses.field(default_factory=lambda: uuid.uuid4().hex)

    def with_seq(self, n):
        return dataclasses.replace(self, seq=n)

    def describe(self):
        return f"{'flag' if self.flag else 'unflag'} {self.antenna}"

    def to_dict(self, json_safe=False):
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, obj):
        return cls(**obj)


def _db_class():
    from cubevis.toolbox.flagging import FlagDB

    class SolutionFlagDB(FlagDB):
        delta_type = SolutionDelta
        JSONL_FORMAT = "test.solutions"
        JSONL_VERSION = 1
    return SolutionFlagDB


def test_flagging_imports_no_application():
    code = ("import sys, cubevis.toolbox.flagging as f, cubevis.toolbox.flagging.commit, "
            "cubevis.toolbox.flagging.db; "
            "print(sorted(m for m in sys.modules if m.startswith('cubevis.toolbox.') and "
            "m.split('.')[2] in ('visplot', 'calplot')))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_db_with_another_delta_type():
    DB = _db_class()
    db = DB()
    seen = []
    db.add_listener(seen.append)
    a = db.add(SolutionDelta("ea01"))
    b = db.add(SolutionDelta("ea02", flag=False))
    assert (a.seq, b.seq) == (1, 2) and len(db) == 2 and db.pending_count == 2
    assert db.undo()[0] == "add" and [d.antenna for d in db] == ["ea01"]
    assert db.redo()[0] == "add" and [d.antenna for d in db] == ["ea01", "ea02"]
    assert db.clear() == 2 and len(db) == 0
    assert db.undo()[0] == "clear" and len(db) == 2
    assert seen == [1, 2, 3, 4, 5, 6] and db.version == 6


def test_jsonl_round_trip_with_another_delta_type():
    DB = _db_class()
    db = DB()
    db.add(SolutionDelta("ea01"))
    db.add(SolutionDelta("ea05", flag=False))
    text = db.to_jsonl({"source": "x.G"})
    hdr, deltas = DB.parse_jsonl(text)
    assert hdr["format"] == "test.solutions" and hdr["version"] == 1 and hdr["source"] == "x.G"
    assert deltas == list(db.deltas())
    again = DB.from_jsonl(text)
    assert list(again.deltas()) == list(db.deltas()) and not again.can_undo()


def test_db_without_a_delta_type_refuses_to_read():
    from cubevis.toolbox.flagging import FlagDB
    with pytest.raises(TypeError):
        FlagDB.parse_jsonl("{}\n")


def test_commit_through_a_context():
    DB = _db_class()
    db = DB()
    db.add(SolutionDelta("ea01"))

    class Ctx:
        def commit_flags(self, deltas):
            self.got = deltas
            return "summary"
    ctx = Ctx()
    assert db.commit(ctx) == "summary" and len(ctx.got) == 1 and len(db) == 0
    assert not db.can_undo()


def test_committer_protocol():
    from cubevis.toolbox.flagging import FlagCommitter
    from cubevis.toolbox.flagging.commit import COMMITTER_METHODS

    class Calplot:
        def flag_commit_capabilities(self):
            return {"format": "caltable", "write": True, "write_reason": ""}

        def commit_pending_flags(self, deltas, **options):
            return {"written": len(deltas), "verified": True, "backup": "b"}

        def list_flag_backups(self):
            return []

        def restore_flag_backup(self, backup_path):
            return {"restored": 0}
    assert isinstance(Calplot(), FlagCommitter)
    assert not isinstance(object(), FlagCommitter)
    assert len(COMMITTER_METHODS) == 4


def test_visplot_readers_are_committers():
    from cubevis.toolbox.flagging.commit import COMMITTER_METHODS
    from cubevis.toolbox.visplot.local_visibility_reader import LocalVisibilityReader
    from cubevis.toolbox.visplot.remote_reduction_context import RemoteReductionContext
    for cls in (LocalVisibilityReader, RemoteReductionContext):
        for m in COMMITTER_METHODS:
            assert callable(getattr(cls, m, None)), (cls.__name__, m)


def test_visplot_flag_db_is_the_shared_one():
    from cubevis.toolbox.flagging.db import FlagDB as Shared
    from cubevis.toolbox.visplot import FlagDB as Exported
    from cubevis.toolbox.visplot.flag_db import FlagDB, JSONL_FORMAT, JSONL_VERSION
    from cubevis.toolbox.visplot.flag_model import FlagDelta
    assert issubclass(FlagDB, Shared) and Exported is FlagDB
    assert FlagDB.delta_type is FlagDelta
    assert (FlagDB.JSONL_FORMAT, FlagDB.JSONL_VERSION) == (JSONL_FORMAT, JSONL_VERSION)
    assert JSONL_FORMAT == "cubevis.visplot.flagdb" and JSONL_VERSION == 2


# --------------------------------------------------------------------------
# M0c2 (2026-12-16): the Export / commit menu's logic (flagging.menu)
# --------------------------------------------------------------------------

import asyncio
import json
import os


class _Committer:
    """A stand-in for calplot's reader: the four FlagCommitter methods."""

    def __init__(self, write=True):
        self.write, self.committed, self.restored = write, [], []

    def flag_commit_capabilities(self):
        return {"format": "caltable", "write": self.write,
                "write_reason": "" if self.write else "read-only table"}

    def commit_pending_flags(self, deltas, **options):
        self.committed.append((list(deltas), options))
        return {"written": len(deltas), "expected_changes": len(deltas),
                "verified": True, "backup": "x.G.backup_1"}

    def list_flag_backups(self):
        return [{"path": "x.G.backup_1", "created": 0.0, "operations": 2}]

    def restore_flag_backup(self, path):
        self.restored.append(path)
        return {"restored": 7}


def _menu(tmp_path, *, remote=False, write=True):
    from cubevis.toolbox.flagging.menu import FlagFileMenu

    class Menu(FlagFileMenu):
        APP_NAME = "calplot"
        BACKUP_EXT = ".bak"

        def __init__(self):
            self.db = _db_class()()
            self.reader = _Committer(write)
            self.is_remote = remote
            self.disk_changes = 0
            self._init_menu()

        def flag_source(self):
            return str(tmp_path / "x.G")

        def write_label(self, caps):
            return "Write flags to the table"

        def _after_disk_change(self):
            self.disk_changes += 1

        def response(self, text, color, *, refresh=True, preview=None, preview_closed=False):
            out = {"notify_text": text or None, "notify_color": color}
            if preview is not None:
                out["preview"] = preview
            if preview_closed:
                out["preview_closed"] = True
            return out
    return Menu()


def _act(m, **msg):
    return asyncio.run(m.menu_action(msg.pop("action"), msg))


def test_menu_imports_no_application():
    code = ("import sys, cubevis.toolbox.flagging.menu; "
            "print(sorted(m for m in sys.modules if m.startswith('cubevis.toolbox.') and "
            "m.split('.')[2] in ('visplot', 'calplot')))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_menu_options_for_another_application(tmp_path):
    m = _menu(tmp_path)
    opts = m.export_options()
    assert [v for v, _ in opts] == ["json", "commit", "load", "restore"]
    assert dict(opts)["commit"] == "Write flags to the table"
    assert dict(opts)["restore"] == "Restore flags from a commit backup (.bak)"
    ro = _menu(tmp_path, write=False)
    assert dict(ro.export_options())["commit"].endswith("-- unavailable")


def test_menu_save_list_and_load(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    m = _menu(tmp_path)
    m.db.add(SolutionDelta("ea01"))
    m.db.add(SolutionDelta("ea02", flag=False))
    r = _act(m, action="export", kind="json", path="")
    assert r["notify_text"].startswith("Wrote 2 operation(s) to ")
    path = r["notify_text"].split(" to ", 1)[1]
    assert os.path.basename(path).startswith("x.G.flags.") and path.endswith(".jsonl")
    hdr = json.loads(open(path).readline())
    assert hdr["format"] == "test.solutions" and hdr["data_format"] == "caltable"
    assert hdr["source"].endswith("x.G")
    # an explicit name is never overwritten
    r = _act(m, action="export", kind="json", path=path)
    assert "already exists" in r["notify_text"]
    found = m.list_flag_files()
    assert [f["path"] for f in found] == [path] and found[0]["this_data"]
    # load into another session: both operations, once
    m2 = _menu(tmp_path)
    r = _act(m2, action="export", kind="load", path=path)
    assert "Loaded 2 pending" in r["notify_text"] and len(m2.db) == 2
    _act(m2, action="export", kind="load", path=path)
    assert len(m2.db) == 2


def test_menu_commit_needs_confirming(tmp_path):
    m = _menu(tmp_path)
    r = _act(m, action="export", kind="commit")
    assert r["notify_text"].startswith("Nothing to write")
    m.db.add(SolutionDelta("ea01"))
    r = _act(m, action="export", kind="commit")
    pid = r["preview"]["id"]
    assert "Write pending flags to the data?" in r["preview"]["html"]
    assert m.reader.committed == [] and len(m.db) == 1
    r = _act(m, action="reject")
    assert r["notify_text"].startswith("Commit cancelled") and len(m.db) == 1
    pid = _act(m, action="export", kind="commit")["preview"]["id"]
    r = _act(m, action="accept", id=pid)
    assert r["notify_text"].startswith("✓ Wrote 1 operation(s) (1 sample changes); verified.")
    assert "backup <b>x.G.backup_1</b>" in r["notify_text"] and r["preview_closed"]
    assert len(m.reader.committed) == 1 and m.reader.committed[0][1] == {}
    assert len(m.db) == 0 and not m.db.can_undo() and m.disk_changes == 1


def test_menu_commit_refused_when_unwritable(tmp_path):
    m = _menu(tmp_path, write=False)
    m.db.add(SolutionDelta("ea01"))
    r = _act(m, action="export", kind="commit")
    assert "unavailable here: read-only table" in r["notify_text"] and "preview" not in r


def test_menu_restore(tmp_path):
    m = _menu(tmp_path)
    r = _act(m, action="export", kind="restore", path="")
    assert "1 backup(s)" in r["notify_text"] and r["export_path"] == "x.G.backup_1"
    r = _act(m, action="export", kind="list_backups")
    assert r["backups"][0][0] == "x.G.backup_1"
    real = tmp_path / "x.G.backup_1"
    real.write_text("")
    pid = _act(m, action="export", kind="restore", path=str(real))["preview"]["id"]
    r = _act(m, action="accept", id=pid)
    assert r["notify_text"].startswith("Restored 7 sample flag(s)") and r["preview_closed"]
    assert m.reader.restored == [str(real)] and m.disk_changes == 1


def test_menu_undo_redo_clear(tmp_path):
    m = _menu(tmp_path)
    assert _act(m, action="undo")["notify_text"] == "Nothing to undo."
    m.db.add(SolutionDelta("ea01"))
    assert _act(m, action="undo")["notify_text"] == "Undone." and len(m.db) == 0
    assert _act(m, action="redo")["notify_text"] == "Redone." and len(m.db) == 1
    assert _act(m, action="clear")["notify_text"].startswith("Cleared 1")
    assert _act(m, action="something else") is None


def test_menu_autosave_in_remote_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    local = _menu(tmp_path)
    assert local.autosaved() is None
    m = _menu(tmp_path, remote=True)
    m.AUTOSAVE_DELAY_S = 600.0        # written only by the calls below
    m.db.add(SolutionDelta("ea01"))
    m._autosave_now()
    auto = m.autosaved()
    assert auto["operations"] == 1
    assert os.sep + os.path.join(".cache", "cubevis", "calplot", "autosave") in auto["path"]
    assert "recover" in dict(m.export_options())
    m.db.clear(record=False)
    r = _act(m, action="export", kind="recover")
    assert "Recovered 1" in r["notify_text"] and len(m.db) == 1
    m.db.clear(record=False)
    m._autosave_now()
    assert m.autosaved() is None
    if m._autosave_timer is not None:
        m._autosave_timer.cancel()


def test_visplot_controller_is_the_menu():
    from cubevis.toolbox.flagging.menu import FlagFileMenu, NOTIFY_OK, NOTIFY_WARN
    from cubevis.toolbox.visplot import flag_controls as fc
    assert issubclass(fc.FlagController, FlagFileMenu)
    assert (fc.NOTIFY_OK, fc.NOTIFY_WARN) == (NOTIFY_OK, NOTIFY_WARN)
    C = fc.FlagController
    assert C.APP_NAME == "visplot" and C.BACKUP_EXT == ".npz"
    assert set(C.COMMIT_KINDS) == {"commit", "commit_casa"}
    # visplot keeps only its overrides; the menu's own logic is not copied
    for name in ("_export_action", "_do_commit", "export_options", "list_flag_files",
                 "load_jsonl", "autosave_path", "menu_action"):
        assert name not in vars(C), name
