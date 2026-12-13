"""Shared test settings.

The app defaults to production with authentication enforced. Tests run in
test mode with auth relaxed and a throwaway database; tests that check
production behaviour override these with monkeypatch.
"""

import os
import tempfile
from pathlib import Path

os.environ["GNOME_ENV"] = "test"
os.environ["GNOME_ENFORCE_AUTH"] = "0"
os.environ["GNOME_DB_PATH"] = str(
    Path(tempfile.mkdtemp(prefix="gnomebusiness-tests-")) / "test.db"
)
