"""Moved to ``cubevis.toolbox.window.iteration_step`` (M0a, 2026-12-16): this name is
the moved module itself, so old imports and monkeypatches reach it."""
import sys
from ..window import iteration_step as _moved
sys.modules[__name__] = _moved
