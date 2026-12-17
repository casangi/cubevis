"""``cubevis.toolbox.window`` -- the window every cubevis application opens.

The pieces visplot and calplot both use: the rail and its drawers, the
toolbar's parts, the status area and its help, the keys, the light and
dark styles, preferences, and opening another data set in a new tab.  A
set of objects inside cubevis that both applications import; no API is
promised outside cubevis (``devel/notes/drs/calplot/calplot_c1_proposal.md``,
section 10, decided 2026-12-16).

Rule: code comes here when a second application needs it, moved as it is
and made general only where that application needs it to be.  What
belongs to one application (its data, selection, plot kinds, presets and
help text) stays with it.  Flagging has its own subpackage
(``cubevis.toolbox.flagging``), the grid and PNG export theirs
(``cubevis.toolbox.gridplot``).

M0a (2026-12-16), moved from ``cubevis.toolbox.visplot`` unchanged:

``theme``
    the light and dark styles for Bokeh's widgets, tabs and tables.
``drawers``
    the rail down the left edge and the drawers it opens (``DRAWER_JS``);
    ``Drawers`` builds them, the application giving each drawer's
    contents (M0b2).
``view_menu``
    the View menu's pop-up (``VIEW_MENU_JS``).
``toolbar``
    the chips' style, small icon buttons, the gear icon.
``status``
    the status area at the bottom and the help shown in it;
    ``StatusArea`` builds it, the application giving the status text and
    its help rows (M0b1).
``page``
    the page around the drawers and plots: its CSS and background, the
    body row and the root column, ``on_document_ready``, and page-wide
    JavaScript installed once (guards on Bokeh's views, no autofill, the
    connection status while a call waits, the "more below" cue) (M0b3).
``prefs``
    preferences: the user file and its layers, grouped by application.
``help_text``
    help in the status area, its marks, and the **?** key.
``iteration_step``
    index arithmetic for ◀ ▶ stepping, in JavaScript and Python.
``open_tab``
    opening another data set in a new browser tab (``WindowGroup``).

The old names (``cubevis.toolbox.visplot.prefs`` and the rest) remain as
aliases of the moved modules, and ``visibility_plotter`` imports each
moved constant under its old name, so existing imports keep working.

Not yet here, still visplot's, because they name visplot's own controls:
the key bindings and their sheet (``_HOTKEYS``, ``_HOTKEYS_JS``), the
chips' contents (``_STEP_SUMMARY_JS``), the theme switch's restyle list
(``_THEME_RESTYLE_JS``) and the toolbar's construction
(``_build_toolbar``).  They come in M0b4, split into what is shared and
what each application passes in.  ``open_tab.list_dir``
still recognizes measurement sets only; calplot adds cal tables.
"""
