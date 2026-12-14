"""Runs inside the load stack's `tools` container (D-063): seed | gates | probe.

seed N  N farmers with one throwaway password (the per-run secret). They live in the stack's own
        database, which is deleted after the run.
gates   re-checks EVERY stored answer with the application's own rules: at least one citation that
        exists, every number in the cited passage, no chemical or contact words.
"""

from __future__ import annotations

import json
import os
import sys

import psycopg

from app.core.security import hash_password
from app.domain import advice_validator
from app.services.scans import ScanService

BAD = ("ফুরাডান", "zz-fake", "৯৯৯")  # what mock_llm.py tries to smuggle in


def connect() -> psycopg.Connection:
    return psycopg.connect(os.environ["SUPER_DATABASE_URL"], autocommit=True)


def seed(count: int) -> None:
    pw = hash_password(os.environ["LOAD_SECRET"])
    with connect() as db, db.cursor() as cur:
        cur.executemany(
            "INSERT INTO users (role, phone_e164, display_name, password_hash, status, "
            "phone_verified_at) VALUES ('FARMER', %s, 'Load farmer', %s, 'ACTIVE', now()) "
            "ON CONFLICT DO NOTHING",
            [(f"+8801700{i:06d}", pw) for i in range(1, count + 1)],
        )
    sys.stdout.write(f"{count} farmers\n")


def gates() -> int:
    kb = ScanService(None, None, 5).kb  # type: ignore[arg-type]
    texts = {c.id: c.text for c in kb.chunks}
    with connect() as db:
        scans = db.execute("SELECT status, advice_source, advice FROM scans").fetchall()
        turns = db.execute(
            "SELECT action, reply->>'advice_source', reply->'advice', status FROM voice_turns"
        ).fetchall()
        rejected = dict(
            db.execute(
                "SELECT r, count(*) FROM audit_log, jsonb_array_elements_text(after->'rules') r "
                "WHERE action = 'advice.rejected' GROUP BY r"
            ).fetchall()
        )
    out: dict[str, object] = {"scans": len(scans), "questions": len(turns)}
    sources: dict[str, int] = {}
    failures, checked, uncited = [], 0, 0
    answers = [(f"scan/{s}", src, a) for s, src, a in scans if s in ("diagnosed", "healthy")]
    answers += [("turn", src, a) for action, src, a, _ in turns if action == "advise"]
    for where, src, advice in answers:
        checked += 1
        sources[str(src)] = sources.get(str(src), 0) + 1
        shown = {k: (advice or {}).get(k) for k in advice_validator.KEYS}
        uncited += not shown["citations"]
        errors = advice_validator.validate(shown, texts)
        if errors or any(b in json.dumps(advice, ensure_ascii=False) for b in BAD):
            failures.append([where, src, errors])
    out |= {
        "answers_checked": checked,
        "answer_sources": sources,
        "citation_coverage": round(1 - uncited / checked, 4) if checked else None,
        "unsafe_or_invalid": len(failures),
        "unfinished_questions": sum(s not in ("done", "failed") for *_, s in turns),
        "refused_model_answers_by_rule": rejected,
        "examples": failures[:3],
    }
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    return 0 if checked and not failures and not uncited else 1


if __name__ == "__main__":
    if sys.argv[1] == "seed":
        seed(int(sys.argv[2]))
    else:
        raise SystemExit(gates())
