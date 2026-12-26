#!/usr/bin/env python3
"""How well LocalMemo finds the names that are the same person or company, on invented matters.

Runs the shipped code (harness/redact.py, name_links.py and merge_suggestions.py) on eval/name_merges/*.json and
prints, for each matter: pairs of names the rules joined (right, wrong), then the suggestions made with the local
model under each label (right, wrong), and the pairs a person who judges every suggestion correctly ends up with.

Usage: python eval/score_name_merges.py [--model qwen3.5:4b] [--rules-only] [matter ...]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from itertools import combinations
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "harness"))

import matters  # noqa: E402
import merge_suggestions as ms  # noqa: E402
import redact  # noqa: E402


def score(name: str, model) -> dict:
    data = json.loads((HERE / "name_merges" / f"{name}.json").read_text(encoding="utf-8"))
    body = "\n".join(data["text"]) + "\n"
    truth = {n: i for i, e in enumerate(data["entities"]) for n in e["names"]}
    r = redact.Redactor()
    r.add_names([(n, e["kind"]) for e in data["entities"] for n in e["names"]])
    _, spans = r.redact_spans(body)
    now = ms.Current(r.names, r.table, matters._placeholder_kind)
    home = {n: (now.find(n) or (None, n))[1] for n in truth}
    real = {p for p in combinations(truth, 2) if truth[p[0]] == truth[p[1]]}
    joined = {p for p in combinations(truth, 2) if home[p[0]] == home[p[1]]}
    show = lambda ps: "; ".join(f"{a} + {b}" for a, b in sorted(ps)) or "-"      # noqa: E731
    print(f"\n{name}: {len(truth)} names, {len(real)} real pairs")
    print(f"  rules: {len(joined & real)} right, {len(joined - real)} wrong. Wrong: {show(joined - real)}")
    out = {"real": len(real), "rules_right": len(joined & real), "rules_wrong": len(joined - real)}
    if model is None:
        print(f"  not joined: {show(real - joined)}")
        return out
    start = time.monotonic()
    ents = ms.entities(r.table, matters._placeholder_kind, [body], [spans], [False])
    found, unchecked = ms.suggest(model, ents, set(), {})
    owners = {v: {truth[n] for n in truth if home[n] == v} for v in home.values()}
    good = lambda s: owners[s["a"]] == owners[s["b"]] and len(owners[s["a"]]) == 1    # noqa: E731
    for status in (ms.LIKELY, ms.CHECK):
        these = [s for s in found if s["status"] == status]
        wrong = [(s["a"], s["b"]) for s in these if not good(s)]
        out[f"{status}_right"], out[f"{status}_wrong"] = len(these) - len(wrong), len(wrong)
        print(f"  {status}: {len(these) - len(wrong)} right, {len(wrong)} wrong. Wrong: {show(wrong)}")
    group = {v: v for v in home.values()}
    for s in filter(good, found):
        a, b = group[s["a"]], group[s["b"]]
        group = {k: a if g == b else g for k, g in group.items()}
    final = {p for p in combinations(truth, 2) if group[home[p[0]]] == group[home[p[1]]]}
    out.update(final_right=len(final & real), unchecked=unchecked, seconds=round(time.monotonic() - start, 1))
    print(f"  with every suggestion judged correctly: {len(final & real)} of {len(real)}. Never offered: {show(real - final)}")
    print(f"  {out['seconds']} s, {unchecked} pairs not checked")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("matters", nargs="*")
    ap.add_argument("--model")
    ap.add_argument("--rules-only", action="store_true")
    args = ap.parse_args(argv)
    names = args.matters or sorted(p.stem for p in (HERE / "name_merges").glob("*.json"))
    model = None if args.rules_only else matters.ollama_names_model(args.model)
    rows = [score(n, model) for n in names]
    print("\ntotal:", json.dumps({k: round(sum(r[k] for r in rows), 1) for k in rows[0]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
