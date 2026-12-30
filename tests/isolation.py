"""Keeps tests away from the owner's settings.json and runs/usage.jsonl. Both paths are read when they are used, so
pointing the modules at a temporary folder is enough."""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "harness"))

import settings_store  # noqa: E402
import usage_ledger  # noqa: E402


def _isolate(add_cleanup) -> Path:
    tmp = Path(tempfile.mkdtemp())
    add_cleanup(shutil.rmtree, tmp, ignore_errors=True)
    for module, name, path in ((settings_store, "SETTINGS_PATH", tmp / "settings.json"),
                               (usage_ledger, "LEDGER_PATH", tmp / "runs" / "usage.jsonl")):
        p = mock.patch.object(module, name, path)
        p.start()
        add_cleanup(p.stop)
    usage_ledger.clear_reservations()
    add_cleanup(usage_ledger.clear_reservations)
    return tmp


def isolate(case) -> Path:
    """For one test, from setUp. Returns the folder that holds both files."""
    return _isolate(case.addCleanup)


def isolate_class(cls) -> Path:
    """For a whole class, from setUpClass."""
    return _isolate(cls.addClassCleanup)
