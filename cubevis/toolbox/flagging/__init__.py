"""cubevis.toolbox.flagging
=========================
Editing flags, whatever holds them: shared by visplot (visibilities in a
measurement set or processing set) and calplot (solutions in a calibration
table).  Not a package of its own: a set of objects both applications
import.

The rule: nothing here imports ``toolbox.visplot`` or ``toolbox.calplot``.
What a flag operation addresses, how it is evaluated against the data and
how the data are written stay with each application; what is here works on
whatever they pass in.

Modules
-------
``db``
    ``FlagDB``: the ordered, undoable list of accepted pending operations
    (deltas), with listeners, a version for caches, and JSON Lines.  An
    application subclasses it to name its delta type and its format
    (visplot: ``visplot/flag_db.py``).  M0c1.
``commit``
    ``FlagCommitter``: the four methods an application's data offer for
    its pending flags to be written, backed up and restored.  M0c1.
``menu``
    ``FlagFileMenu``: the Export / commit menu's logic -- save, load,
    recover, list and restore backups, write with its confirmation,
    autosave in remote sessions -- as a mixin of the application's flag
    controller, with hooks for what is the application's.  M0c2.

Still visplot's, to move next: the flag strip's frame (pin, Undo / Redo /
Clear, the count, the reason, how pending flags are shown), M0c3.  The flag reaches,
the filters and the evaluation of a drawn box stay visplot's: they are
about visibilities.

Package location
----------------
``cubevis/cubevis/toolbox/flagging/``
"""

from .commit import FlagCommitter
from .db import FlagDB
from .menu import FlagFileMenu

__all__ = ["FlagCommitter", "FlagDB", "FlagFileMenu"]
