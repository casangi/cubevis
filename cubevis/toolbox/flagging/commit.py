"""flagging.commit
=================
``FlagCommitter`` -- what an application's data must offer for its pending
flags to be written, backed up and restored (M0c1, 2026-12-16).

The Export / commit menu talks only to this.  In visplot it is the reader
(``LocalVisibilityReader``, the remote reduction context, the data
backends), which already had these four methods; they write with
``visplot/flag_commit.py`` (arcae for an MSv2, zarr for an MSv4).  calplot's
reader gets them in C2, over ``cubevis.xarray.caltab``'s ``commit_flags``,
``list_flag_backups`` and ``restore_flags``.

The four methods
----------------
``flag_commit_capabilities() -> dict``
    What the menu may offer for this data:

    * ``"format"`` -- a short name of the data format (visplot: ``"msv2"``
      or ``"msv4"``);
    * ``"write"`` (bool) and ``"write_reason"`` -- whether flags can be
      written, and why not;
    * anything else the application's menu uses (visplot's ``"casa"``,
      ``"casa_reason"``, ``"casa_version"`` for its CASA ``flagdata``
      path).

``commit_pending_flags(deltas, **options) -> dict``
    Make *deltas* (in order; delta objects or their ``to_dict`` forms)
    permanent, after saving what they replace to a backup; then read the
    result back and compare it with the expected result.  The report:

    * ``"written"`` / ``"expected_changes"`` -- flags changed (0: nothing
      to do, the data were already in that state);
    * ``"verified"`` (bool) -- the read-back matched; otherwise
      ``"mismatches"`` and ``"mismatch_kinds"``
      (``should_be_flagged``, ``should_be_unflagged``, ``collateral``);
    * ``"backup"`` -- the backup's path;
    * anything else the application reports (visplot: ``"rows"``,
      ``"version_name"``, ``"history"``, ``"frames_refreshed"``,
      ``"method"``, ``"timing"``).

    Options are the application's (visplot: ``method="casa"``).

``list_flag_backups() -> list``
    The commit backups of this data, newest first:
    ``[{"path", "created", "operations", ...}]``; a ``"summary"`` (text),
    when given, is what the menu shows instead of the operations
    (calplot's backups count solutions and rows).

``restore_flag_backup(path) -> dict``
    Put back the flags a commit replaced.  The report says how much:
    ``"restored"`` (samples) or ``"restored_rows"``.

A committer clears whatever pending state it was given itself; the menu
empties the application's ``FlagDB`` (``clear(record=False)``) after a
commit returns.
"""

from __future__ import annotations

from typing import Any, Protocol, Sequence, runtime_checkable

__all__ = ["FlagCommitter", "COMMITTER_METHODS"]

COMMITTER_METHODS = ("flag_commit_capabilities", "commit_pending_flags",
                     "list_flag_backups", "restore_flag_backup")


@runtime_checkable
class FlagCommitter(Protocol):
    """Writes, backs up and restores an application's flags (see the
    module docstring for what each method returns)."""

    def flag_commit_capabilities(self) -> dict: ...

    def commit_pending_flags(self, deltas: Sequence[Any], **options) -> dict: ...

    def list_flag_backups(self) -> list: ...

    def restore_flag_backup(self, backup_path: str) -> dict: ...
