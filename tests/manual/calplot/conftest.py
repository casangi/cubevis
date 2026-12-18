"""calplot tests see the built-in defaults, not the developer's own
preferences (``~/.config/cubevis/prefs.json``), as visplot's do: calplot
reads its group of them since C1e2 (theme, Save PNG's pattern).  Set
CUBEVIS_PREFS before running to test with a preference file."""
import os

os.environ.setdefault("CUBEVIS_PREFS", "none")
