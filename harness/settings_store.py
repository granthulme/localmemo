"""The app's settings, kept on disk in settings.json (git-ignored) so every browser and job sees the same ones.

Standard library only. config.py imports this module lazily, inside its functions, so there is no import cycle
and config.py still works on its own for install.py.

- load(path) / load_with_meta(path): the settings merged over DEFAULTS; a damaged field falls back to its default.
- update(patch, path): validate, merge and write atomically (mode 0600) under a lock.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from pathlib import Path

import config

SETTINGS_PATH = config.ROOT / "settings.json"
ALLOWED_CONTEXT_WINDOWS = (32768, 65536, 131072)
ALLOWED_BUDGET_ENFORCEMENT = ("warn", "block")
MAX_MONTHLY_BUDGET_USD = 100_000.0
MAX_MODEL_NAME = 120
DEFAULTS = {"localModel": "", "contextWindow": 65536, "monthlyBudgetUsd": 50.0, "budgetEnforcement": "warn"}

_SAFE_MODEL = re.compile(r"^[A-Za-z0-9._:\-]+$")          # as _SAFE in app/server.py
_lock = threading.Lock()


class SettingsError(ValueError):
    """A setting that is unknown or not allowed."""


def _local_model(v):
    if not isinstance(v, str):
        raise SettingsError("localModel must be text")
    v = v.strip()
    if v and (len(v) > MAX_MODEL_NAME or v in (".", "..") or not _SAFE_MODEL.fullmatch(v)):
        raise SettingsError("localModel is not a valid model name")
    return v


def _context_window(v):
    if not isinstance(v, int) or isinstance(v, bool) or v not in ALLOWED_CONTEXT_WINDOWS:
        raise SettingsError(f"contextWindow must be one of {', '.join(map(str, ALLOWED_CONTEXT_WINDOWS))}")
    return v


def _monthly_budget(v):
    # The range check also refuses NaN and the infinities.
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= MAX_MONTHLY_BUDGET_USD:
        raise SettingsError(f"monthlyBudgetUsd must be a number from 0 to {MAX_MONTHLY_BUDGET_USD:,.0f}")
    return round(float(v), 2)


def _budget_enforcement(v):
    if v not in ALLOWED_BUDGET_ENFORCEMENT:
        raise SettingsError(f"budgetEnforcement must be one of {', '.join(ALLOWED_BUDGET_ENFORCEMENT)}")
    return v


_CHECKS = {"localModel": _local_model, "contextWindow": _context_window, "monthlyBudgetUsd": _monthly_budget,
           "budgetEnforcement": _budget_enforcement}


def validate_patch(patch: dict) -> dict:
    if not isinstance(patch, dict):
        raise SettingsError("expected a JSON object")
    unknown = sorted(str(k) for k in set(patch) - set(DEFAULTS))
    if unknown:
        raise SettingsError(f"unknown setting: {', '.join(unknown)}")
    return {k: _CHECKS[k](v) for k, v in patch.items()}


def _target(path: Path | None) -> Path:
    return SETTINGS_PATH if path is None else Path(path)


def load_with_meta(path: Path | None = None) -> tuple[dict, bool]:
    """(settings, whether they are saved on disk)."""
    out = dict(DEFAULTS)
    try:
        stored = json.loads(_target(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return out, False
    except (OSError, ValueError):
        return out, True
    if isinstance(stored, dict):
        for key, check in _CHECKS.items():
            if key in stored:
                try:
                    out[key] = check(stored[key])
                except SettingsError:
                    pass
    return out, True


def load(path: Path | None = None) -> dict:
    return load_with_meta(path)[0]


def update(patch: dict, path: Path | None = None) -> dict:
    """Change some settings and return all of them."""
    clean = validate_patch(patch)
    target = _target(path)
    with _lock:
        target.parent.mkdir(parents=True, exist_ok=True)          # the lock file is opened in it
        with config._file_lock(target):
            merged = {**load(target), **clean}
            fd, tmp = tempfile.mkstemp(prefix=".settings.", dir=str(target.parent))
            try:
                os.chmod(tmp, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(merged, fh, indent=1)
                    fh.write("\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, target)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
    return merged
