"""Validation of `kb/banned_pesticides.yaml` (spec 10.1, V5). Pure logic.

Every entry needs a registered source and the order that bans it; nothing is listed from memory.
The list may be incomplete, so chemical advice must stay disabled.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from typing import Any

_ID = re.compile(r"^[a-z0-9_]{3,64}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STATUSES = frozenset({"banned", "restricted"})


def problems(data: Any, source_ids: Collection[str], blocked_terms: Collection[str]) -> list[str]:
    """Everything wrong with the list (empty = valid)."""
    if not isinstance(data, Mapping) or not isinstance(data.get("entries"), list):
        return ["top-level 'entries' list is required"]
    out: list[str] = []
    if not isinstance(data.get("complete"), bool):
        out.append("'complete' must be true or false")
    if data.get("chemical_advice_enabled") is not False:
        out.append("chemical_advice_enabled must stay false until a person signs the list off")
    if not data["entries"]:
        out.append("no entries")
    blocked = {t.lower() for t in blocked_terms}
    seen: set[str] = set()
    for entry in data["entries"]:
        eid = str(entry.get("id", ""))
        if not _ID.match(eid) or eid in seen:
            out.append(f"{eid or '?'}: bad or duplicate id")
        seen.add(eid)
        out += [f"{eid}: {p}" for p in _entry_problems(entry, source_ids, blocked)]
    return out


def _entry_problems(
    entry: Mapping[str, Any], source_ids: Collection[str], blocked: set[str]
) -> list[str]:
    out: list[str] = []
    if entry.get("status") not in STATUSES:
        out.append(f"status must be one of {sorted(STATUSES)}")
    if entry.get("source_id") not in source_ids:
        out.append("source_id is not in kb/sources.yaml")
    if not str(entry.get("order_no", "")).strip():
        out.append("order_no is required")
    if not _DATE.match(str(entry.get("order_date", ""))):
        out.append("order_date must be YYYY-MM-DD")
    if not entry.get("names_bn") or not entry.get("names_en"):
        out.append("Bangla and English names are required")
    names = [str(n) for key in ("names_bn", "names_en") for n in entry.get(key) or []]
    missing = [n for n in names if n.lower() not in blocked]
    if missing:
        out.append(f"the advice validator does not block {missing}")
    return out
