"""How often the agent gets the outcome right, and what a rescue costs. See `evals/run.py`."""

import sys
from pathlib import Path

# The app lives in backend/; make `python -m evals.run` work from the repo root.
_BACKEND = str(Path(__file__).resolve().parents[1] / "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
