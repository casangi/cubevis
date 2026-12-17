"""Moved to ``cubevis.toolbox.window.help_text`` (M0a, 2026-12-16): this name is
the moved module itself, so old imports and monkeypatches reach it."""
import sys
from ..window import help_text as _moved
sys.modules[__name__] = _moved
