"""P5 gate data checks (spec 20, Phase 5): `python scripts/check_kb.py`. Exit 1 on any problem.

- every document has publisher, edition and licence note (the sources.yaml validator);
- every banned-pesticide entry has a registered source and is blocked by the advice validator;
- the fallback cards match the KB and every citation resolves to an existing chunk;
- Recall@8 was recorded for legacy and hybrid on the current golden set. The value is printed,
  not judged: a result below target is something to report, not a reason to edit the questions.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run as a plain script too

from app.domain import advice_validator, banned, rag_fusion
from app.rag import cards, golden, sources
from app.services.scans import load_kb

KB = golden.ROOT / "kb"
HYBRID = f"hybrid_max{rag_fusion.MAX_PER_PAGE}_per_page"


def problems() -> tuple[list[str], str]:
    registry = sources.load(KB / "sources.yaml")
    out = sources.validate(registry)
    ids = {d["id"] for d in registry["documents"]}
    listed = yaml.safe_load((KB / "banned_pesticides.yaml").read_text(encoding="utf-8"))
    out += banned.problems(listed, ids, advice_validator.BLOCKED_TERMS)

    by_id = load_kb().by_id()
    out += [f"chunk {c.id}: unregistered source" for c in by_id.values() if c.source_id not in ids]
    stored = cards.CARDS_FILE.read_text(encoding="utf-8")
    if stored != cards.render():
        out.append("fallback cards are out of date")
    for name, card in json.loads(stored)["cards"].items():
        if not card["citations"] or set(card["citations"]) - set(by_id):
            out.append(f"card {name}: citation does not resolve")

    data = golden.load_golden(chunk_ids=by_id)
    runs = sorted(golden.OUT_DIR.glob("retrieval-*.json"))
    if not runs:
        return [*out, "no recorded retrieval eval"], ""
    run = json.loads(runs[-1].read_text(encoding="utf-8"))
    if run["golden_version"] != data["version"]:
        out.append("the recorded eval used another golden set")
    if HYBRID not in run["results"]:
        return [*out, "the recorded eval has no hybrid result"], ""
    known = {n: run["results"][n]["known_disease"]["recall_at_8"] for n in ("legacy", HYBRID)}
    unknown = {n: run["results"][n]["open"]["recall_at_8"] for n in ("legacy", HYBRID)}
    return out, f"Recall@8 known disease {known}; open question {unknown} ({runs[-1].name})"


def main() -> int:
    found, summary = problems()
    for line in found:
        sys.stderr.write(line + "\n")
    sys.stdout.write((summary or "check_kb failed") + "\n")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
