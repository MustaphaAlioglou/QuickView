"""Start QuickView from the checkout without changing the caller's directory."""
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qv.app.window import main

raise SystemExit(main())
