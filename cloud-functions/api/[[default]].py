"""EdgeOne Makers Python 3.10 ASGI Cloud Function catch-all entry point.

Serves every ``/api/*`` route via the existing FastAPI application in
``prototype-py/app/main.py``. Note that ``cloud-functions/api/clips/[filename].js``
takes precedence for authenticated Blob audio clip delivery.
"""

from __future__ import annotations

import sys
from pathlib import Path

_THIS_FILE = Path(__file__).resolve()
_REPO_ROOT = _THIS_FILE.parents[2]
_PROTOTYPE_DIR = _REPO_ROOT / "prototype-py"

for _p in (str(_PROTOTYPE_DIR), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.main import app  # noqa: E402, F401
