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
