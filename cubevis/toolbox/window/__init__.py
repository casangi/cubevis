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
    the light and dark styles for Bokeh's widgets, tabs and tables, and
    the theme switch's restyle (``THEME_RESTYLE_JS``, M0b4), which
    recolors each part of the window it is given.
``drawers``
    the rail down the left edge and the drawers it opens (``DRAWER_JS``);
    ``Drawers`` builds them, the application giving each drawer's
    contents (M0b2).
``view_menu``
    the View menu's pop-up (``VIEW_MENU_JS``).
``toolbar``
    the chips' style, small icon buttons, the gear icon; the chips
    (``step_chips``, their script ``chips_js`` around the application's
    values) and the toolbar row with its separators (``toolbar_row``)
    (M0b4).
``keys``
    the frame an application's keys run in (``keys_js``): where keys
    act, typing and modifiers left alone, the key sheet on **?**, Esc
    closing the drawer; the application gives its key cases and the
    sheet's rows (M0b4).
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

Still visplot's, because they are visplot's own: its key table and key
cases (``_HOTKEYS``, ``_HOTKEY_CASES_JS``), its chips' values
(``_STEP_VALUES_JS``), which controls go on its toolbar
(``_build_toolbar``), and the theme switch's callback around the restyle
(it asks visplot's server side for re-shaded images).  Flagging's shared
parts move in M0c (``cubevis.toolbox.flagging``).

Opened up for calplot in M0d (2026-12-18): ``status.hover`` and
``StatusArea.hover`` (help while the pointer is over a control, moved from
visplot's ``_hover``); ``help_text.PREFIXES`` and ``INDEX_LABELS`` (a help
label prefix and index per application, ``vp-`` and ``cp-``, which the
documentation extension shares); ``open_tab.list_dir(want=)``, which lists
calibration tables too (kind ``"caltable"``), and
``open_tab.sibling_arguments(data_arguments=, path_arg=)``; and the
``calplot`` preferences group.
"""
