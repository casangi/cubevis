"""Moved to ``cubevis.toolbox.window.open_tab`` (M0a, 2026-12-16): this name is
the moved module itself, so old imports and monkeypatches reach it."""
import sys
from ..window import open_tab as _moved
sys.modules[__name__] = _moved
