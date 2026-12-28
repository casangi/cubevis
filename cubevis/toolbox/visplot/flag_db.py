"""flag_db.py
============
visplot's ``FlagDB``: the shared store (``cubevis.toolbox.flagging.db``,
M0c1, 2026-12-16) holding visplot's ``FlagDelta`` (``flag_model.py``) and
writing visplot's JSON Lines format.  See the shared module for what it
does: an ordered, undoable list of accepted pending flag operations, never
touching disk.

Pending flags become permanent through the Export / commit menu
(``flag_controls``), which writes with the reader's
``commit_pending_flags`` (``flag_commit``) and then empties the DB.

Package location
----------------
``cubevis/cubevis/toolbox/visplot/flag_db.py``
"""

from __future__ import annotations

from ..flagging.db import FlagDB as _SharedFlagDB
from .flag_model import FlagDelta

__all__ = ["FlagDB", "JSONL_FORMAT", "JSONL_VERSION"]

JSONL_FORMAT = "cubevis.visplot.flagdb"
JSONL_VERSION = 2


class FlagDB(_SharedFlagDB):
    """Ordered, undoable store of accepted pending ``FlagDelta`` s.

    Parameters
    ----------
    max_undo : int
        Maximum number of operations kept for undo (``0`` = unlimited).
        Older history is forgotten; the deltas themselves stay.
    """

    delta_type = FlagDelta
    JSONL_FORMAT = JSONL_FORMAT
    JSONL_VERSION = JSONL_VERSION
