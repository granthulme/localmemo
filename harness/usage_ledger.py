"""What Savant mapping calls cost: an append-only local ledger (runs/usage.jsonl) and the monthly budget.

Standard library only. The ledger never holds document text, prompts, file names or matter names: only ids and
numbers. Names are looked up when it is shown.

- record_call(...) / record(...): one line per completed Savant call.
- summarize(entries, month): totals for GET /api/usage.
- reserve_budget(...) / release_budget(...): a send holds its estimated cost until its real cost is recorded, so two
  sends at once cannot both slip under the cap.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import config
import settings_store

LEDGER_PATH = config.ROOT / "runs" / "usage.jsonl"
CHARS_PER_TOKEN = 3.2                        # as in matters.py: used only when a reply reports no usage
# SubQ Savant 1.5 standard list prices, USD per million tokens. Output includes reasoning.
DEFAULT_INPUT_USD_PER_M = 0.10
DEFAULT_OUTPUT_USD_PER_M = 0.50
DEFAULT_CACHED_INPUT_USD_PER_M = 0.01
MAX_LISTED = 100
OPERATION_LABELS = {
    "client_map": "Client matter map",
    "client_questions": "Client matter (clarifying questions)",
    "client_resume": "Client matter (resumed map)",
    "public_map": "Public authority map",
    "public_terms": "Public authority vocabulary",
    "public_situations": "Public authority situations",
}
_MONTH = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")

_ledger_lock = threading.Lock()
_budget_lock = threading.Lock()              # guards _inflight; never held while taking it again
_inflight: dict[str, float] = {}             # reservation id (a job id) -> estimated USD


def _target(path: Path | None) -> Path:
    return LEDGER_PATH if path is None else Path(path)


# ---------------------------------------------------------------- prices

def _rate(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return v if math.isfinite(v) and v >= 0 else default


def pricing_rates() -> dict:
    return {"inputPerMillion": _rate("SAVANT_INPUT_USD_PER_M", DEFAULT_INPUT_USD_PER_M),
            "outputPerMillion": _rate("SAVANT_OUTPUT_USD_PER_M", DEFAULT_OUTPUT_USD_PER_M),
            "cachedInputPerMillion": _rate("SAVANT_CACHED_INPUT_USD_PER_M", DEFAULT_CACHED_INPUT_USD_PER_M)}


def estimate_cost_usd(input_tokens: int, output_tokens: int = 0, cached_tokens: int = 0,
                      rates: dict | None = None) -> float:
    """Cached tokens are part of the input count, and reasoning tokens part of the output count."""
    r = rates or pricing_rates()
    input_tokens = max(0, input_tokens)
    cached = min(input_tokens, max(0, cached_tokens))
    cost = ((input_tokens - cached) * r["inputPerMillion"] + cached * r["cachedInputPerMillion"]
            + max(0, output_tokens) * r["outputPerMillion"]) / 1_000_000
    return round(cost, 6)


# ---------------------------------------------------------------- usage of one call

def _get(obj, name: str):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _count(v) -> int:
    return max(0, int(v)) if _is_number(v) else 0


def extract_usage(usage) -> dict:
    """Token counts from a Responses API usage object (dict, SDK object or None)."""
    return {"input_tokens": _count(_get(usage, "input_tokens")),
            "output_tokens": _count(_get(usage, "output_tokens")),
            "cached_tokens": _count(_get(_get(usage, "input_tokens_details"), "cached_tokens")),
            "reasoning_tokens": _count(_get(_get(usage, "output_tokens_details"), "reasoning_tokens")),
            "has_usage": _is_number(_get(usage, "input_tokens"))}


# ---------------------------------------------------------------- the ledger

def record(*, kind: str, operation: str, target_id: str, model: str, input_tokens: int, output_tokens: int = 0,
           cached_tokens: int = 0, reasoning_tokens: int = 0, outbound_chars: int = 0,
           estimated_tokens_only: bool = False, path: Path | None = None) -> dict:
    """Append one call. Raises on a disk error: callers must not let that stop a paid map."""
    rates = pricing_rates()
    entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": kind, "operation": operation,
             "target_id": target_id, "model": model, "input_tokens": input_tokens, "output_tokens": output_tokens,
             "cached_tokens": cached_tokens, "reasoning_tokens": reasoning_tokens, "outbound_chars": outbound_chars,
             "estimated_cost_usd": estimate_cost_usd(input_tokens, output_tokens, cached_tokens, rates),
             "estimated_tokens_only": estimated_tokens_only, "rates": rates}
    target = _target(path)
    with _ledger_lock:
        target.parent.mkdir(parents=True, exist_ok=True)          # the lock file is opened in it
        with config._file_lock(target):
            with open(target, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
    return entry


def record_call(usage, *, kind: str, operation: str, target_id: str, model: str, outbound_chars: int) -> dict:
    """record() for a finished call. When the reply reported no usage, input tokens are estimated from its size."""
    u = extract_usage(usage)
    known = u.pop("has_usage")
    if not known:
        u["input_tokens"] = math.ceil(outbound_chars / CHARS_PER_TOKEN)
    return record(kind=kind, operation=operation, target_id=target_id, model=model, outbound_chars=outbound_chars,
                  estimated_tokens_only=not known, **u)


def recorder(kind: str, operation: str, target_id: str, model: str) -> Callable[[Any, int], None]:
    """An on_usage callback for build_map.call_json that never raises: a ledger error must not stop a build."""
    def on_usage(usage, chars: int) -> None:
        try:
            record_call(usage, kind=kind, operation=operation, target_id=target_id, model=model, outbound_chars=chars)
        except Exception as exc:  # noqa: BLE001
            print(f"  Spend was not recorded ({type(exc).__name__}); the build continues.", flush=True)
    return on_usage


def read_entries(path: Path | None = None) -> list[dict]:
    """Every readable line, oldest first. Blank or damaged lines are skipped."""
    out = []
    try:
        with open(_target(path), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and isinstance(entry.get("ts"), str):
                    out.append(entry)
    except FileNotFoundError:
        pass
    return out


def _cost(entry: dict) -> float:
    v = entry.get("estimated_cost_usd")
    return max(0.0, float(v)) if _is_number(v) else 0.0


def _this_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _in_month(entries: list[dict], month: str) -> list[dict]:
    return [e for e in entries if e["ts"].startswith(month + "-")]


def _usd(entries: list[dict]) -> float:
    return round(sum(map(_cost, entries)), 6)


def summarize(entries: list[dict], month: str | None = None,
              resolve_name: Callable[[str, str], str] | None = None) -> dict:
    """Totals for `month` (UTC, "YYYY-MM"; default the present one), all-time totals, and the latest calls of any
    month. Raises ValueError for a bad month. `resolve_name(kind, target_id)` gives the name to show now."""
    month = _this_month() if month is None else month
    if not isinstance(month, str) or not _MONTH.fullmatch(month):
        raise ValueError("month must be YYYY-MM")
    names: dict[tuple[str, str], str] = {}

    def name(e: dict) -> str:
        key = (str(e.get("kind")), str(e.get("target_id")))
        if key not in names:
            names[key] = resolve_name(*key) if resolve_name else key[1]
        return names[key]

    mtd = _in_month(entries, month)
    public = [e for e in mtd if e.get("kind") == "public"]
    client = [e for e in mtd if e.get("kind") != "public"]
    groups: dict[tuple[str, str], list[dict]] = {}
    for e in mtd:
        groups.setdefault((str(e.get("kind")), str(e.get("target_id"))), []).append(e)

    def tokens(rows: list[dict], key: str) -> int:
        return sum(_count(e.get(key)) for e in rows)

    by_matter = [{"kind": kind, "targetId": tid, "name": name(rows[0]), "costUsd": _usd(rows), "calls": len(rows),
                  "inputTokens": tokens(rows, "input_tokens"), "outputTokens": tokens(rows, "output_tokens")}
                 for (kind, tid), rows in groups.items()]
    newest = sorted(entries, key=lambda e: e["ts"])[::-1][:MAX_LISTED]
    return {"month": month,
            "mtd": {"totalUsd": _usd(mtd), "publicUsd": _usd(public), "publicCount": len(public),
                    "clientUsd": _usd(client), "clientCount": len(client),
                    "inputTokens": tokens(mtd, "input_tokens"), "outputTokens": tokens(mtd, "output_tokens"),
                    "cachedTokens": tokens(mtd, "cached_tokens"),
                    "reasoningTokens": tokens(mtd, "reasoning_tokens"), "calls": len(mtd)},
            "allTime": {"totalUsd": _usd(entries), "calls": len(entries)},
            "byMatter": sorted(by_matter, key=lambda x: -x["costUsd"]),
            "entries": [{**e, "targetName": name(e),
                         "operationLabel": OPERATION_LABELS.get(e.get("operation"), str(e.get("operation")))}
                        for e in newest],
            "rates": pricing_rates()}


# ---------------------------------------------------------------- the monthly budget

def _check_budget_unlocked(estimated_input_tokens: int, *, settings: dict | None = None,
                           ledger_path: Path | None = None, now_month: str | None = None,
                           include_inflight: bool = True) -> dict:
    """The caller holds _budget_lock. Only input can be estimated before a send: output is not known yet."""
    settings = settings_store.load() if settings is None else settings
    estimated = estimate_cost_usd(estimated_input_tokens, 0, 0)
    mtd = _usd(_in_month(read_entries(ledger_path), now_month or _this_month()))
    inflight = round(sum(_inflight.values()), 6) if include_inflight else 0.0
    budget = float(settings["monthlyBudgetUsd"])
    projected = round(mtd + inflight + estimated, 6)
    return {"budgetUsd": budget, "enforcement": settings["budgetEnforcement"], "mtdUsd": mtd,
            "inFlightUsd": inflight, "estimatedUsd": estimated, "projectedUsd": projected,
            "exceeded": budget > 0 and projected > budget}


def check_budget(estimated_input_tokens: int, *, settings: dict | None = None, ledger_path: Path | None = None,
                 now_month: str | None = None, include_inflight: bool = True) -> dict:
    with _budget_lock:
        return _check_budget_unlocked(estimated_input_tokens, settings=settings, ledger_path=ledger_path,
                                      now_month=now_month, include_inflight=include_inflight)


def reserve_budget(reservation_id: str, estimated_input_tokens: int, *, confirm_budget: bool = False,
                   settings: dict | None = None, ledger_path: Path | None = None,
                   now_month: str | None = None) -> tuple[bool, dict]:
    """Hold a send's estimated cost, or refuse: over the cap, "block" always refuses and "warn" does until the user
    confirms. Returns (allowed, the figures)."""
    with _budget_lock:
        info = _check_budget_unlocked(estimated_input_tokens, settings=settings, ledger_path=ledger_path,
                                      now_month=now_month)
        if info["exceeded"] and (info["enforcement"] == "block" or not confirm_budget):
            return False, info
        _inflight[reservation_id] = info["estimatedUsd"]
        return True, info


def release_budget(reservation_id: str) -> None:
    """Safe to call twice."""
    with _budget_lock:
        _inflight.pop(reservation_id, None)


def clear_reservations() -> None:
    """For tests."""
    with _budget_lock:
        _inflight.clear()
